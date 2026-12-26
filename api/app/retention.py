"""How long PhotonVox keeps records of 911 and alert email, and the daily deletion of what is older (December audit VOX-A-11).

| Kind (`RETENTION_DELETE`'s word) | Rows | Kept |
|---|---|---|
| `911-calls` | closed problems `emergency_call` (911 and 933 dialed), `emergency_second_way` and `app_dialer_failed`; what an app told of 911 dialed in it (`emergency_dial`) | `RETENTION_911_MONTHS` after the call |
| `911-confirmations` | the 911 notice a person confirmed (`emergency_notice`) | `RETENTION_911_CONFIRMATION_MONTHS` after the person no longer has the line |
| `911-mail` | alert email that tells of 911 (`exempt`, or about a problem that is, or that is not there any more) | `RETENTION_911_MONTHS` |
| `alert-mail` | every other alert email, the daily summary too | `RETENTION_ALERT_MAIL_DAYS` |

**Nothing is deleted unless `RETENTION_DELETE` names the kind** (empty by default: the 911 periods wait for Connor's attorney). Until then the figures are
what WOULD go: Platform > Records and `manage retention` show them, with the oldest rows.

Every doubt keeps a record longer: a call counts from when it was recorded as over, never from a phone's own clock; a confirmation counts from the first
daily look that found the line gone, and no longer counts once the person has it back; an email still waiting to be sent is never deleted. The audit log is
append-only and is not part of this, and the engine keeps its own call records. Deleted rows stay in the backups until those are replaced.

Runs in the monitor's daily clean-up (app/monitor/collector.py), as the system.
"""
from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Tuple

from sqlalchemy import and_, delete, exists, func, or_, select, update
from sqlalchemy.orm import Session

from app import audit
from app.alerts import EXEMPT_KINDS
from app.config import settings
from app.models import AlertMail, AppDevice, AppDeviceEvent, MonitorProblem, PhoneSystem, PhoneSystemVersion, PhoneUserLink, Tenant

CALLS, CONFIRMATIONS, MAIL_911, MAIL = "911-calls", "911-confirmations", "911-mail", "alert-mail"
SHOWN = 50          # rows shown of each kind, the oldest first


def months_before(now: datetime, months: int) -> datetime:
    """The same day of the month, `months` earlier (the last day of a month that has no such day)."""
    y, m = divmod(now.year * 12 + now.month - 1 - months, 12)
    return now.replace(year=y, month=m + 1, day=min(now.day, monthrange(y, m + 1)[1]))


@dataclass(frozen=True)
class Rows:
    """One table's part of a kind: which of its rows are of the kind, the moment each counts from (null: it does not count yet), what it is in a word."""
    model: Any
    of_kind: Any
    since: Any
    what: Callable[[Any], str]


@dataclass(frozen=True)
class Kind:
    key: str
    title: str
    counts_from: str
    kept: Callable[[], str]
    before: Callable[[datetime], datetime]
    rows: Tuple[Rows, ...]


def _call(p: MonitorProblem) -> str:
    if p.kind == "app_dialer_failed":
        return "The app could not open the phone's dialer for 911"
    if p.kind == "emergency_second_way":
        return "A carrier did not take a 911 call"
    return f"{(p.data or {}).get('dialed') or '911'} was dialed"


def _kinds() -> List[Kind]:
    P, E, M = MonitorProblem, AppDeviceEvent, AlertMail
    # About a problem that is gone: only the ones of 911 are ever deleted (below), so it counts as about 911.
    pid = func.unnest(M.problem_ids).column_valued("pid")
    lost = select(pid).where(~exists().where(P.id == pid)).correlate(M).exists()
    about_911 = or_(M.exempt, exists().where(P.id == func.any(M.problem_ids), P.kind.in_(sorted(EXEMPT_KINDS))), lost)
    done = M.status != "queued"
    months = lambda n: f"{n // 12} year{'s' if n != 12 else ''}" if n % 12 == 0 else f"{n} months"  # noqa: E731
    return [
        Kind(CALLS, "911 calls", "the call", lambda: months(settings.retention_911_months), lambda now: months_before(now, settings.retention_911_months),
             (Rows(P, and_(P.kind.in_(("emergency_call", "emergency_second_way", "app_dialer_failed")), P.closed_at.is_not(None)), P.closed_at, _call),
              Rows(E, E.type == "emergency_dial", E.received_at, lambda e: "911 was dialed in the app"))),
        Kind(CONFIRMATIONS, "Confirmations of the 911 notice", "the person no longer having the line", lambda: months(settings.retention_911_confirmation_months),
             lambda now: months_before(now, settings.retention_911_confirmation_months),
             (Rows(E, E.type == "emergency_notice", E.line_ended_at, lambda e: f"Notice {(e.data or {}).get('version') or ''} confirmed".replace("  ", " ")),)),
        Kind(MAIL_911, "Alert email about 911", "the email", lambda: months(settings.retention_911_months), lambda now: months_before(now, settings.retention_911_months),
             (Rows(M, and_(done, about_911), M.created_at, lambda m: m.subject),)),
        Kind(MAIL, "Other alert email", "the email", lambda: f"{settings.retention_alert_mail_days} days", lambda now: now - timedelta(days=settings.retention_alert_mail_days),
             (Rows(M, and_(done, ~about_911), M.created_at, lambda m: m.subject),)),
    ]


def mark_lines(s: Session, now: datetime) -> None:
    """Note on each confirmation when its person was first found without the line, and forget it when they have the line again.

    A person signed in with PhotonID has the line while linked to it or signed in on a device of it. A device paired with an admin's code names no person: the
    line counts as theirs while that device is signed in, or the user is in the organization's phone system (as it runs, or its draft)."""
    E, D, L, PS, V = AppDeviceEvent, AppDevice, PhoneUserLink, PhoneSystem, PhoneSystemVersion
    linked = exists().where(L.tenant_id == E.tenant_id, L.person_id == E.person_id, L.user_key == E.user_key)
    signed_in = exists().where(D.tenant_id == E.tenant_id, D.person_id == E.person_id, D.user_key == E.user_key, D.revoked_at.is_(None))
    paired = exists().where(D.id == E.device_id, D.revoked_at.is_(None))
    in_draft = exists().where(PS.tenant_id == E.tenant_id, PS.draft["users"].has_key(E.user_key))  # noqa: W601 - JSONB's own operator
    running = exists().where(PS.tenant_id == E.tenant_id, V.phone_system_id == PS.id, V.number == PS.published_version,
                             V.document["users"].has_key(E.user_key))  # noqa: W601
    has_line = or_(and_(E.person_id.is_not(None), or_(linked, signed_in)), and_(E.person_id.is_(None), or_(paired, in_draft, running)))
    mine = E.type == "emergency_notice"
    s.execute(update(E).where(mine, E.line_ended_at.is_(None), ~has_line).values(line_ended_at=now).execution_options(synchronize_session=False))
    s.execute(update(E).where(mine, E.line_ended_at.is_not(None), has_line).values(line_ended_at=None).execution_options(synchronize_session=False))


def overview(s: Session, now: datetime) -> List[Dict[str, Any]]:
    """Each kind as staff see it: how long it is kept, how many there are, how many are past it, the oldest of those, and whether they are deleted."""
    out = []
    for k in _kinds():
        before = k.before(now)
        kept, due, shown = 0, 0, []
        for r in k.rows:
            kept += s.execute(select(func.count()).select_from(r.model).where(r.of_kind)).scalar_one()
            due += s.execute(select(func.count()).select_from(r.model).where(r.of_kind, r.since < before)).scalar_one()
            rows = s.execute(select(r.model, r.since, Tenant.name).outerjoin(Tenant, Tenant.id == r.model.tenant_id)
                             .where(r.of_kind, r.since < before).order_by(r.since).limit(SHOWN)).all()
            shown += [{"since": since.isoformat(), "organization": name, "what": r.what(row)} for row, since, name in rows]
        shown.sort(key=lambda x: x["since"])
        out.append({"key": k.key, "title": k.title, "period": k.kept(), "counts_from": k.counts_from, "deletes": k.key in settings.retention_deletes,
                    "stored": kept, "due": due, "before": before.isoformat(), "oldest": shown[:SHOWN]})
    return out


def run(s: Session, now: datetime) -> Dict[str, int]:
    """The daily pass: note which lines ended, then delete what is past its period, only of the kinds RETENTION_DELETE names. Each deletion is in the audit
    log as a count (what was deleted is gone, so its content is not repeated there). Returns the counts; commits."""
    mark_lines(s, now)
    gone: Dict[str, int] = {}
    # A 911 email is known by its problem too, so email goes before the problems it is about.
    for k in sorted(_kinds(), key=lambda k: k.key == CALLS):
        if k.key not in settings.retention_deletes:
            continue
        before = k.before(now)
        n = sum(s.execute(delete(r.model).where(r.of_kind, r.since < before).execution_options(synchronize_session=False)).rowcount for r in k.rows)
        if n:
            gone[k.key] = n
            audit.record(s, actor_id=None, actor_label="monitor", actor_source="platform", action="retention.deleted", target_type="record", target_id=k.key,
                         count=n, before=before.isoformat(), period=k.kept())
    s.commit()
    return gone
