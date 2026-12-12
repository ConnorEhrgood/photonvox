"""Nothing watches itself alone (docs/STEP5-PLAN.md decision 9): the worker checks the monitor every minute (CHECK_EVERY_S). The monitor
writes `monitor_state.last_cycle_at` after each pass that collected; when that is more than STALE_AFTER old, or the monitor has never
written it while the worker has been running that long, Photon staff (OPS_ALERT_EMAIL) get "monitoring stopped": once, then every
REMIND_EVERY while it lasts, and "monitoring is running again" once it is back. Meanwhile the pane and the feed say their data is stale.

What the worker remembers of it (when it last told staff) lives in its own state, so a restarted worker tells staff once more.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app import mail
from app.config import settings
from app.models import MonitorState

log = logging.getLogger("photonvox.monitor.watchdog")

CHECK_EVERY_S = 60
STALE_AFTER = timedelta(minutes=5)
REMIND_EVERY = timedelta(hours=1)
STOPPED = "PhotonVox: monitoring stopped"
RESUMED = "PhotonVox: monitoring is running again"


def _when(t: Optional[datetime]) -> str:
    return t.strftime("%Y-%m-%d %H:%M UTC") if t else "never"


def check(db: Session, state: Dict[str, Any], now: datetime, send: mail.Sender = mail.send) -> Optional[str]:
    """One look: "stopped" or "resumed" when staff were told so now, else None. `state` is the worker's own (it keeps `monitor_watch_since`,
    when it began watching, and `monitor_told_at`, when it last said "stopped")."""
    row = db.get(MonitorState, 1)
    last = row.last_cycle_at if row is not None else None
    since = state.setdefault("monitor_watch_since", now)
    stale = now - last >= STALE_AFTER if last is not None else now - since >= STALE_AFTER
    told = state.get("monitor_told_at")
    if stale:
        if told is not None and now - told < REMIND_EVERY:
            return None
        age = f"{int((now - last).total_seconds() // 60)} minutes ago" if last is not None else "not since the worker started"
        body = (f"PhotonVox's monitor has not completed a pass since {_when(last)} ({age}).\n\n"
                "Phones, sites and engines are not being watched meanwhile: the pane and the PhotonConsole feed show their data as stale, "
                "and no monitoring alert can be sent.\n\n"
                "Look at the `monitor` service on the host (docker compose ps monitor; docker compose logs --tail 100 monitor). This email "
                "is repeated every hour while it lasts.")
        _tell(STOPPED, body, send)
        state["monitor_told_at"] = now
        return "stopped"
    if told is not None:
        _tell(RESUMED, f"PhotonVox's monitor completed a pass at {_when(last)}: monitoring is running again.", send)
        state.pop("monitor_told_at", None)
        return "resumed"
    return None


def _tell(subject: str, body: str, send: mail.Sender) -> None:
    if not settings.ops_alert_email:
        log.warning("%s (OPS_ALERT_EMAIL is not set: no email sent)", subject)
        return
    log.warning("%s: telling %s", subject, "staff")
    send(settings.ops_alert_email, subject, body)
