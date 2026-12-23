"""Nothing watches itself alone (docs/STEP5-PLAN.md decision 9): the worker checks the monitor, and its own directory copy, every minute
(CHECK_EVERY_S).

- **The monitor.** It writes `monitor_state.last_cycle_at` after each pass in which a round stored what the rules decided
  (app/monitor/collector.py). When that is more than STALE_AFTER old, or the monitor has never written it while the worker has been
  running that long, Photon staff (OPS_ALERT_EMAIL) get "monitoring stopped": once, then every REMIND_EVERY while it lasts, and
  "monitoring is running again" once it is back. Meanwhile the pane and the feed say their data is stale.
- **Each engine.** While the monitor runs, an engine (an instance whose role is active or standby) whose round keeps failing is collected
  by nobody: a login that cannot be unsealed, a published document that no longer validates, a write the database refuses. Its
  `instance_health.collected_at` then stops, and the rules' own `monitoring_blind` never opens, since no round reaches them. When that is
  STALE_AFTER old (or, with no row, the worker has seen the engine in that role that long), staff get "engines not monitored" naming them:
  once, again hourly or when another joins them, and "every engine is monitored again" once none is left. Not judged while the monitor
  itself is stopped: its own email says so.
- **The directory copy** (December audit VOX-A-4). Who may do what is decided from PhotonVox's copy of the PhotonID directory. When a pull has not
  succeeded for COPY_STALE_AFTER (the directory unreachable, its key refused, or one change the copy cannot take, which holds back every change
  after it), a person removed there keeps their access here and their phone app stays signed in. Staff get "the directory copy has stopped":
  once, hourly while it lasts, and "the directory copy is up to date again" after. Not judged where no directory is configured.

What the worker remembers of it (when it last told staff, which engines it has seen) lives in its own state, so a restarted worker tells
staff once more.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import mail
from app.config import settings
from app.models import InstanceHealth, MonitorState, PbxInstance, SyncState
from app.monitor.collector import ACTIVE_ROLES

log = logging.getLogger("photonvox.monitor.watchdog")

CHECK_EVERY_S = 60
STALE_AFTER = timedelta(minutes=5)
REMIND_EVERY = timedelta(hours=1)
STOPPED = "PhotonVox: monitoring stopped"
RESUMED = "PhotonVox: monitoring is running again"
ENGINES = "PhotonVox: engines not monitored"
ENGINES_BACK = "PhotonVox: every engine is monitored again"
COPY_STALE_AFTER = timedelta(minutes=15)          # three missed pulls (settings.directory_pull_every_s, 5 minutes)
COPY = "PhotonVox: the directory copy has stopped"
COPY_BACK = "PhotonVox: the directory copy is up to date again"


def _when(t: Optional[datetime]) -> str:
    return t.strftime("%Y-%m-%d %H:%M UTC") if t else "never"


def check(db: Session, state: Dict[str, Any], now: datetime, send: mail.Sender = mail.alert) -> Optional[str]:
    """One look: what staff were told now ("stopped", "resumed", "engines", "engines back", "copy", "copy back", comma-separated when more than
    one), else None. `state` is the worker's own (it keeps `monitor_watch_since`, when it began watching, `monitor_told_at`, when it last said
    "stopped", the engines' `monitor_engines_seen`, `monitor_engines_told_at` and `monitor_engines_told`, and the copy's `copy_watch_since` and
    `copy_told_at`)."""
    stale, said = _monitor(db, state, now, send)
    told = [said] if said else []
    if not stale:
        said = _engines(db, state, now, send)
        told += [said] if said else []
    if settings.directory_url:
        said = _copy(db, state, now, send)
        told += [said] if said else []
    return ", ".join(told) or None


def _monitor(db: Session, state: Dict[str, Any], now: datetime, send: mail.Sender) -> Tuple[bool, Optional[str]]:
    """Whether the monitor's heartbeat is stale, and what staff were told of it now."""
    row = db.get(MonitorState, 1)
    last = row.last_cycle_at if row is not None else None
    since = state.setdefault("monitor_watch_since", now)
    stale = now - last >= STALE_AFTER if last is not None else now - since >= STALE_AFTER
    told = state.get("monitor_told_at")
    if stale:
        if told is not None and now - told < REMIND_EVERY:
            return True, None
        age = f"{int((now - last).total_seconds() // 60)} minutes ago" if last is not None else "not since the worker started"
        body = (f"PhotonVox's monitor has not completed a pass since {_when(last)} ({age}).\n\n"
                "Phones, sites and engines are not being watched meanwhile: the pane and the PhotonConsole feed show their data as stale, "
                "and no monitoring alert can be sent.\n\n"
                "Look at the `monitor` service on the host (docker compose ps monitor; docker compose logs --tail 100 monitor). This email "
                "is repeated every hour while it lasts.")
        _tell(STOPPED, body, send)
        state["monitor_told_at"] = now
        return True, "stopped"
    if told is not None:
        _tell(RESUMED, f"PhotonVox's monitor completed a pass at {_when(last)}: monitoring is running again.", send)
        state.pop("monitor_told_at", None)
        return False, "resumed"
    return False, None


def _engines(db: Session, state: Dict[str, Any], now: datetime, send: mail.Sender) -> Optional[str]:
    """The engines the monitor has not completed a round of for STALE_AFTER while it runs, and what staff were told of them now."""
    rows = db.execute(select(PbxInstance.id, PbxInstance.name, InstanceHealth.collected_at)
                      .outerjoin(InstanceHealth, InstanceHealth.instance_id == PbxInstance.id)
                      .where(PbxInstance.role.in_(ACTIVE_ROLES)).order_by(PbxInstance.name)).all()
    seen: Dict[str, datetime] = state.setdefault("monitor_engines_seen", {})
    ids = {str(iid) for iid, _n, _c in rows}
    for k in [k for k in seen if k not in ids]:          # no longer collected (draining, removed): seen afresh if it comes back
        del seen[k]
    late: List[Tuple[str, Optional[datetime]]] = []
    for iid, name, collected in rows:
        first = seen.setdefault(str(iid), now)
        if now - max(collected or first, first) >= STALE_AFTER:
            late.append((name, collected))
    told_at: Optional[datetime] = state.get("monitor_engines_told_at")
    told_names = set(state.get("monitor_engines_told", ()))
    names = {n for n, _c in late}
    if late:
        if told_at is not None and now - told_at < REMIND_EVERY and names <= told_names:
            return None
        lines = "\n".join(f"- {n}: last collected {_when(c)}" for n, c in late)
        minutes = int(STALE_AFTER.total_seconds() // 60)
        body = (f"PhotonVox's monitor is running, but it has not completed a round of these engines for {minutes} minutes or more:\n"
                f"{lines}\n\n"
                "Their phones, sites and problems are not being updated meanwhile: the pane shows what was last read, and no monitoring "
                "alert can be sent for them.\n\n"
                "Look for \"the round of instance <name> failed\" in the monitor's log (docker compose logs --tail 200 monitor). This "
                "email is repeated every hour while it lasts.")
        _tell(ENGINES, body, send)
        state["monitor_engines_told_at"], state["monitor_engines_told"] = now, sorted(names)
        return "engines"
    if told_at is not None:
        _tell(ENGINES_BACK, f"PhotonVox's monitor is completing its rounds of every engine again ({', '.join(sorted(told_names))}).", send)
        state.pop("monitor_engines_told_at", None)
        state.pop("monitor_engines_told", None)
        return "engines back"
    return None


def _copy(db: Session, state: Dict[str, Any], now: datetime, send: mail.Sender) -> Optional[str]:
    """How long the directory copy has gone without a pull that succeeded (counted from when this worker began, if later: a worker started after
    a long stop pulls within its first pass), and what staff were told of it now."""
    row = db.get(SyncState, 1)
    last = row.last_ok_at if row is not None else None
    since = state.setdefault("copy_watch_since", now)
    told = state.get("copy_told_at")
    if now - max(last or since, since) >= COPY_STALE_AFTER:
        if told is not None and now - told < REMIND_EVERY:
            return None
        kind = (row.last_error or "").split(":")[0] if row is not None else ""
        body = (f"PhotonVox last brought its copy of the PhotonID directory up to date at {_when(last)}.\n\n"
                "Until it does again, nothing changed in PhotonID since then counts in PhotonVox: a person removed there keeps their access here and "
                "their phone app stays signed in, and new people, sites and organizations do not appear.\n\n"
                f"The last try failed with: {kind or 'nothing was recorded (the worker may not be pulling at all)'}. Platform shows the whole error; "
                "the worker's log too (docker compose logs --tail 200 worker). If one change cannot be stored, every change after it waits "
                "behind it. This email is repeated every hour while it lasts.")
        _tell(COPY, body, send)
        state["copy_told_at"] = now
        return "copy"
    if told is not None:
        _tell(COPY_BACK, f"PhotonVox brought its copy of the PhotonID directory up to date at {_when(last)}.", send)
        state.pop("copy_told_at", None)
        return "copy back"
    return None


def _tell(subject: str, body: str, send: mail.Sender) -> None:
    if not settings.ops_alert_email:
        log.warning("%s (OPS_ALERT_EMAIL is not set: no email sent)", subject)
        return
    log.warning("%s: telling %s", subject, "staff")
    send(settings.ops_alert_email, subject, body)
