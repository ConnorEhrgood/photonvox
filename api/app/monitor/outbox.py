"""The alerts' sweep and outbox, in the monitor process (docs/STEP5-PLAN.md §3.7, WP7): app/alerts.py decides, this reads and writes.

- **The sweep** (`Outbox.sweep`, called by the collector after each pass, at most every SWEEP_EVERY_S): it opens and closes the problem of a
  rejected 911 address that a site uses (emergency_address_invalid, which no cycle owns), Telnyx's, the transfers' and staff's change_stuck, reads the
  problems that may be due (open ones, those recovered lately, 911 calls that ended lately), asks alerts.due() what is due now, works out each
  organization's recipients (alerts.recipients) and the emails (alerts.mails), and **records them before anything is sent**: the alert_mail
  rows (queued, or skipped with the reason) and the problems' notices, in one transaction. Once a day it makes Photon staff's daily summary
  (alerts.summary). It never sends.
- **The sender** (`Outbox.send_due`, on a thread of its own while this monitor holds the lock): every queued email whose time has come is
  sent through mail.alert (the alert stream; MAIL_SINK in development) and committed as sent at once. A failure is tried again after a
  growing wait (alerts.retry_wait: 60 s doubling to an hour), at most TRIES_MAX times (911 email TRIES_911), then failed (the daily summary lists it). A person
  whose access has ended meanwhile (to any organization the email is about) is not mailed, and what is queued goes only as the mode now
  allows (alerts switched off send nothing more; the shadow week, Photon staff's, and 911 email to the addresses an organization set). So a
  slow or failing mail service never delays the collection, a monitor stopped between recording and sending sends after its restart, once,
  and a stop between sending and its commit resends one email at most: for alerts a duplicate is better than a loss.

Recipients are read as the system (alerts are the platform's to send); what an organization's people read of the outbox is migration
0016's policies and routes/alerts.py's.
"""
from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app import alerts, mail, token_age
from app.access import Grant, is_active
from app.carrier import PROVIDER_CARRIERS, balance, carrier, port_rules, port_views, ports
from app.carrier.e911 import address_hash, state_for_staff
from app.carrier.telnyx import REFUSED_KEY
from app.config import settings
from app.db import SystemSession
from app.document import calls
from app.document.model import PhoneSystem as Document
from app.document.validate import emergency_caller_id, emergency_lines
from app.emergency import not_checked, unsent
from app.engine import service
from app.models import (Access, AlertMail, AlertSetting, AppDevice, AppDeviceEvent, AuditLog, CarrierConnection, EmergencyLocation, EmergencyNumber,
                        EndpointStatus, Enrollment, GatewayPush, HeldNumber, IntegrationToken, MonitorProblem, PbxInstance, Person, Phone, PhoneSystem,
                        PhoneSystemVersion, PortRequest, Site, Tenant, utcnow)
from app.monitor import pane, rules, store
from app.phones import enroll

log = logging.getLogger("photonvox.monitor.alerts")

SWEEP_EVERY_S = 5.0            # the sweep after a pass, at most this often (its holds are minutes; the pane shows a problem at once anyway)
ADDRESSES_EVERY = timedelta(minutes=1)
SEND_EVERY_S = 2.0             # the sender looks for queued email this often
SEND_BUDGET_S = 60.0           # and stops after this long in one look (it looks again at once)
AGENTS_MAX = 20                # unrecognized User-Agents listed in the daily summary
GONE = "Not sent: the person no longer has access to PhotonVox."
NO_TOKEN = "Not sent: no Postmark token on this server."
SHADOWED = "Not sent: alerts were switched to the shadow week (MONITOR_ALERTS=staff) before it went."
STUCK_AFTER = timedelta(hours=1)          # an enrollment not done by then is told to staff (its own tries end within minutes, a removal's wait too)
GATEWAY_AFTER = timedelta(minutes=10)     # and pushes to a gateway that fail for this long
READY_BEFORE = timedelta(days=3)          # from then on a number that would ring nobody is an alert
LATE_AFTER = timedelta(hours=2)           # after the confirmed time
TRANSFER_KINDS = ("port_attention", "port_not_ready", "port_late")
ENDED_LATELY = timedelta(days=3)          # a transfer that is over is looked at this long: its numbers may still ring nobody, or Telnyx ended it
Clock = Callable[[], datetime]


def _untold(text: str) -> str:
    """A failure's sentence for staff: without what it tells the customer about Photon (settings.photon_told), and without its full stop."""
    return re.sub(r"\s*\((?:Photon has been told|contact Photon)\)", "", alerts.clean(text, 300)).rstrip(". ")


def item(row: Any) -> alerts.Item:
    """A problem row as alerts see it."""
    s = lambda v: str(v) if v is not None else None  # noqa: E731
    return alerts.Item(str(row.id), row.kind, row.subject, row.audience, row.whose, row.words or "", row.opened_at, row.since, s(row.tenant_id),
                       s(row.site_id), s(row.instance_id), dict(row.data or {}), row.cleared_at, row.closed_at, row.close_reason,
                       row.notified_at, row.recovery_notified_at, row.staff_notified_at, row.staff_recovery_notified_at, row.acknowledged_at)


def settings_of(row: Optional[AlertSetting]) -> Tuple[Dict[str, alerts.SiteSetting], List[str], List[str]]:
    """(site id -> its settings, the extra addresses, the person ids opted out) of one organization's alert_setting row."""
    if row is None:
        return {}, [], []
    sites = {str(k): alerts.SiteSetting.from_json(v) for k, v in (row.sites or {}).items()}
    return sites, [str(a) for a in (row.extra_emails or [])][:alerts.EXTRA_EMAILS_MAX], [str(p) for p in (row.optouts or [])]


class Outbox:
    """The sweep and the sender. `deliver` sends one email (to, subject, body) and returns its reference, or None when nothing could be
    sent (no Postmark token); `clock` gives the time."""

    def __init__(self, sessions: Callable[[], Session] = SystemSession, deliver: mail.Sender = mail.alert, clock: Clock = utcnow) -> None:
        self.sessions, self.deliver, self.clock = sessions, deliver, clock
        self.active = threading.Event()        # set while this monitor holds the lock: only then does the sender send
        self.swept_at: Optional[datetime] = None
        self.addresses_at: Optional[datetime] = None
        self.digest_day: Optional[str] = None
        self.docs: Dict[Tuple[str, int], Document] = {}
        self.failing: Dict[uuid.UUID, datetime] = {}      # instance -> since when its gateway's pushes are seen failing
        self.thread: Optional[threading.Thread] = None

    # ---- the sweep ----

    def maybe_sweep(self, now: datetime) -> int:
        """The sweep, unless one ran less than SWEEP_EVERY_S ago. Never raises: a failed sweep is logged and tried again next pass."""
        if self.swept_at is not None and (now - self.swept_at).total_seconds() < SWEEP_EVERY_S:
            return 0
        self.swept_at = now
        try:
            return self.sweep(now)
        except Exception:  # noqa: BLE001 - alerts must never stop the collection
            log.exception("alerts: the sweep failed")
            return 0

    def sweep(self, now: datetime) -> int:
        """Record what is due now. Returns how many emails were recorded (queued or skipped)."""
        if self.addresses_at is None or now - self.addresses_at >= ADDRESSES_EVERY:
            self.addresses_at = now
            self._addresses(now)
            self._carrier(now)
            self._changes(now)
            self._dials(now)
            try:
                self._transfers(now)
            except Exception as e:  # noqa: BLE001 - what tells staff of a transfer may never keep back what tells them of 911
                log.warning("alerts: the transfers: %s", type(e).__name__)
        with self.sessions() as db:
            rows = self._candidates(db, now)
            items = [item(r) for r in rows]
            ctx = self._context(db, items, now)
            dues = alerts.due(items, ctx, now)
            recorded = 0
            if dues:
                world = replace(self._world(db, dues, ctx, now), started=self._went(db, [d.item for d in dues if d.event == "recovery"], "start"))
                made = alerts.mails(dues, world, self._counts(db, now))
                self._record(db, made, now)
                for d in dues:
                    db.execute(update(MonitorProblem).where(MonitorProblem.id == uuid.UUID(d.item.id))
                               .values({alerts.NOTICE_COLUMNS[(d.audience, d.event)]: now}))
                recorded = len(made)
                for m in made:
                    log.info("alerts: %s %s email about %d problem(s): %s%s", m.audience, m.event, len(m.problem_ids), m.status,
                             f" ({m.reason})" if m.reason else "")
            db.commit()
        return recorded + self._digest(now)

    def _candidates(self, db: Session, now: datetime) -> List[MonitorProblem]:
        """Open problems; those closed as recovered lately whose start was told and recovery not yet; 911 calls that ended lately, not yet
        told; and problems closed lately whose re-announcement hold (alerts.held_until) a problem now open may need."""
        P = MonitorProblem
        told_not_back = or_(and_(P.notified_at.is_not(None), P.recovery_notified_at.is_(None)),
                            and_(P.staff_notified_at.is_not(None), P.staff_recovery_notified_at.is_(None)))
        return db.execute(select(P).where(or_(
            P.closed_at.is_(None),
            and_(P.closed_at >= now - alerts.RECOVERY_LOOKBACK, P.close_reason == alerts.RECOVERED, told_not_back),
            and_(P.kind == "emergency_call", P.closed_at >= now - alerts.EMERGENCY_LOOKBACK,
                 or_(P.notified_at.is_(None), P.staff_notified_at.is_(None))),
            and_(P.closed_at >= now - alerts.REANNOUNCE_AFTER, or_(P.recovery_notified_at.is_not(None), P.staff_recovery_notified_at.is_not(None),
                                                                   P.acknowledged_at.is_not(None))),
        )).order_by(P.opened_at, P.id)).scalars().all()

    def _doc(self, db: Session, tenant_id: str) -> Optional[Document]:
        ps = db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(tenant_id))).scalar_one_or_none()
        if ps is None or ps.published_version is None:
            return None
        key = (str(ps.id), int(ps.published_version))
        if key not in self.docs:
            v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                            PhoneSystemVersion.number == ps.published_version)).scalar_one_or_none()
            if v is None:
                return None
            self.docs = {k: d for k, d in self.docs.items() if k[0] != key[0]}
            self.docs[key] = Document.model_validate(v.document)
        return self.docs[key]

    def _context(self, db: Session, items: Sequence[alerts.Item], now: datetime) -> alerts.Context:
        open_items = [i for i in items if i.closed_at is None]
        recent = [i for i in items if i.closed_at is not None]
        live = {(i.kind, i.subject) for i in open_items}
        before = [i for i in recent if (i.kind, i.subject) in live]
        held = alerts.held_until(before, self._went(db, before, "recovery"))
        tenants = {i.tenant_id for i in items if i.tenant_id}
        sites: Dict[str, alerts.SiteSetting] = {}
        for row in db.execute(select(AlertSetting).where(AlertSetting.tenant_id.in_([uuid.UUID(t) for t in tenants]))).scalars() if tenants else ():
            sites.update(settings_of(row)[0])
        maintenance = {str(i.id): i.maintenance_until for i in db.execute(select(PbxInstance).where(PbxInstance.maintenance_until > now)).scalars()}
        open_now: Dict[str, bool] = {}
        for t in sorted({i.tenant_id for i in open_items if i.kind == "phone_offline" and i.tenant_id
                         and sites.get(i.site_id or "", alerts.SiteSetting()).open_hours_only}):
            doc = self._doc(db, t)
            tz = {str(s.id): s.timezone for s in db.execute(select(Site).where(Site.tenant_id == uuid.UUID(t))).scalars()}
            for sid, s in (doc.sites.items() if doc else ()):
                hours = doc.hours.get(s.hours) if s.hours else None
                open_now[sid] = alerts.is_open(hours.model_dump() if hours else None, tz.get(sid) or "America/New_York", now)
        return alerts.Context(sites, maintenance, open_now, held, settings.alert_phone_or_site)

    def _world(self, db: Session, dues: Sequence[alerts.Due], ctx: alerts.Context, now: datetime) -> alerts.World:
        tenants = sorted({d.item.tenant_id for d in dues if d.item.tenant_id})
        tids = [uuid.UUID(t) for t in tenants]
        site_rows = db.execute(select(Site).where(Site.tenant_id.in_(tids)).order_by(Site.name)).scalars().all() if tids else []
        first_tz: Dict[str, str] = {}
        for s in site_rows:
            first_tz.setdefault(str(s.tenant_id), s.timezone or "America/New_York")
        orgs = {str(t.id): alerts.Org(t.name, t.slug or "", first_tz.get(str(t.id), "America/New_York"), bool(t.demo), t.status == "removed")
                for t in db.execute(select(Tenant).where(Tenant.id.in_(tids))).scalars()} if tids else {}
        instance_ids = {d.item.instance_id for d in dues if d.item.instance_id}
        instances = {str(i.id): (i.name, bool(i.simulated)) for i in db.execute(
            select(PbxInstance).where(PbxInstance.id.in_([uuid.UUID(x) for x in instance_ids]))).scalars()} if instance_ids else {}
        people: Dict[Tuple[str, Optional[str]], List[alerts.Recipient]] = {}
        meanwhile: Dict[str, str] = {}
        for t in tenants:
            mine = [d for d in dues if d.item.tenant_id == t and d.audience == "partner"]
            if not mine:
                continue
            row = db.get(AlertSetting, uuid.UUID(t))
            _sites, extra, optouts = settings_of(row)
            members = [alerts.Member(str(p.id), p.name or "", p.email or "", bool(p.active), Grant.from_row(a)) for a, p in db.execute(
                select(Access, Person).join(Person, Person.id == Access.person_id).where(Access.tenant_id == uuid.UUID(t))).all()]
            org = orgs.get(t)
            for site in sorted({d.item.site_id for d in mine}, key=str):
                people[(t, site)] = alerts.recipients(members, site, extra, optouts, now, org is None or org.removed)[1]
            meanwhile.update(self._meanwhile(db, t, [d.item for d in mine if d.event == "start"]))
        sites = {str(s.id): (s.name, s.timezone or "America/New_York") for s in site_rows}
        return alerts.World(orgs, instances, sites, meanwhile, people, settings.ops_alert_email, settings.monitor_alerts, settings.web_url)

    def _meanwhile(self, db: Session, tenant_id: str, items: Sequence[alerts.Item]) -> Dict[str, str]:
        """What callers get while the phones are offline (pane.meanwhile, as the Dashboard says it)."""
        wanted = [i for i in items if i.kind in ("site_offline", "phone_offline")]
        doc = self._doc(db, tenant_id) if wanted else None
        if doc is None:
            return {}
        ring = {u.extension: u.ring for u in doc.users.values()}
        apps = {e.extension: str(e.site_id) for e in db.execute(select(EndpointStatus).where(
            EndpointStatus.tenant_id == uuid.UUID(tenant_id), EndpointStatus.kind == "user")).scalars()
            if e.app_devices and ring.get(e.extension, "everywhere") != "desk"}
        return pane.meanwhile(wanted, {k: s.unreachable for k, s in doc.sites.items()},  # type: ignore[arg-type]
                              {u.extension: u.voicemail for u in doc.users.values()}, apps, *calls.offline_by_extension(doc))

    @staticmethod
    def _went(db: Session, items: Sequence[alerts.Item], event: str) -> Set[Tuple[str, str]]:
        """(problem id, audience) whose `event` (start | recovery) email went out: an email recorded with that notice (the same sweep, so the
        same time) that was queued, sent or failed; in the shadow week, a partner email that went to Photon staff as its shadow copy."""
        by_id = {i.id: i for i in items}
        if not by_id:
            return set()
        out: Set[Tuple[str, str]] = set()
        for m in db.execute(select(AlertMail).where(AlertMail.event != "digest",
                                                    AlertMail.problem_ids.overlap([uuid.UUID(i) for i in by_id]))).scalars():
            went = m.status in ("queued", "sent", "failed") or (m.reason == alerts.STAFF_MODE and settings.monitor_alerts == "staff")
            for pid in m.problem_ids:
                it = by_id.get(str(pid))
                if it is not None and went and m.created_at == alerts.notice(it, m.audience, event):
                    out.add((it.id, m.audience))
        return out

    def _counts(self, db: Session, now: datetime) -> alerts.Counts:
        """What was queued or sent (not exempt, not the daily summary) in the last hour and day, per address and by the installation."""
        c = alerts.Counts()
        staff = settings.ops_alert_email.lower()
        hour = now - timedelta(hours=1)
        for pid, address, audience, at in db.execute(select(AlertMail.to_person_id, AlertMail.to_address, AlertMail.audience, AlertMail.created_at)
                                                     .where(AlertMail.created_at >= now - timedelta(days=1), AlertMail.status.in_(("queued", "sent")),
                                                            AlertMail.exempt.is_(False), AlertMail.event != "digest")).all():
            key = (str(pid) if pid is not None else f"address:{address.lower()}" if audience == "partner" and address
                   and address.lower() != staff else None)
            if key is not None:
                c.day[key] = c.day.get(key, 0) + 1
                c.hour[key] = c.hour.get(key, 0) + (at >= hour)
            c.all_hour += at >= hour
        return c

    @staticmethod
    def _record(db: Session, made: Iterable[alerts.Mail], now: datetime) -> None:
        rows = [{"id": uuid.uuid4(), "tenant_id": uuid.UUID(m.tenant_id) if m.tenant_id else None, "audience": m.audience, "event": m.event,
                 "problem_ids": [uuid.UUID(i) for i in m.problem_ids], "to_person_id": uuid.UUID(m.to_person_id) if m.to_person_id else None,
                 "to_address": m.to_address[:320], "subject": m.subject[:200], "body": m.body, "exempt": m.exempt, "status": m.status,
                 "reason": m.reason[:200] if m.reason else None, "tries": 0, "created_at": now} for m in made]
        if rows:
            db.execute(pg_insert(AlertMail).values(rows))

    # ---- a rejected 911 address (emergency_address_invalid: no cycle owns it) ----

    def _addresses(self, now: datetime) -> None:
        with self.sessions() as db:
            rejected = db.execute(select(EmergencyLocation).where(EmergencyLocation.status == "rejected")).scalars().all()
            tids = sorted({loc.tenant_id for loc in rejected}, key=str)
            sites = {str(s.id): s for s in db.execute(select(Site).where(Site.tenant_id.in_(tids))).scalars()} if tids else {}
            systems = {str(p.tenant_id): p for p in db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id.in_(tids))).scalars()} \
                if tids else {}
            wants = []
            for loc in rejected:
                site, ps = sites.get(str(loc.site_id)), systems.get(str(loc.tenant_id))
                if site is None or site.status != "active" or loc.key not in self._keys_in_use(db, ps, str(loc.site_id)):
                    continue                    # an address no site uses (a key left behind, a removed site): nothing to enter again
                note = alerts.clean(loc.note, 200)
                words = (f"Photon could not validate {site.name}'s 911 address" + (f": {note}" if note else "")
                         + ". Enter it again in PhotonVox (Sites).")
                wants.append(rules.Want("emergency_address_invalid", f"location:{loc.id}", words, loc.validated_at or loc.created_at,
                                        tenant_id=str(loc.tenant_id), site_id=str(loc.site_id), instance_id=str(ps.instance_id) if ps else None,
                                        data={"key": loc.key}))
            open_rows = db.execute(select(MonitorProblem).where(MonitorProblem.kind == "emergency_address_invalid",
                                                                MonitorProblem.closed_at.is_(None))).scalars().all()
            t = rules.track([store.problem_from_row(r) for r in open_rows], wants, now)
            changed = [store.problem_updates(p) for p in t.kept + t.cleared + t.closed]
            if changed:
                db.execute(update(MonitorProblem), changed)
            if t.opened:
                db.execute(pg_insert(MonitorProblem).values([store.problem_columns(p) for p in t.opened]))
            db.commit()

    # ---- Telnyx (carrier_key_refused, e911_lost: no cycle owns them either) ----

    def _carrier(self, now: datetime) -> None:
        """Open and close staff's three Telnyx problems (docs/TELNYX.md): the balance is low (app/carrier/balance.py: the worker reads it
        every hour), the key is refused (the connection holds the refused-key sentence, which the
        worker's sweep clears when Telnyx accepts the key again), and a number a published phone system uses for 911 is not registered any more.
        Each is one problem per subject while it lasts: staff are told once at its start (alerts.due), and once when it has been good for
        RECOVER_AFTER. The words name the organization and the number, never the key or the address."""
        with self.sessions() as db:
            wants = []
            conn = db.execute(select(CarrierConnection).where(CarrierConnection.provider == "telnyx")).scalar_one_or_none()
            if conn is not None and conn.last_error == REFUSED_KEY:
                wants.append(rules.Want("carrier_key_refused", "carrier:telnyx",
                                        "Telnyx refused PhotonVox's key. Numbers can not be ordered or registered and 911 registrations can not be "
                                        "checked until a new key is set (manage carrier-set telnyx).", min(conn.updated_at, now)))
            low = balance.low_since(conn.last_balance, conn.last_ok_at) if conn is not None else None
            if low is not None:
                wants.append(rules.Want("carrier_balance_low", "balance:telnyx", f"The balance at Telnyx is ${balance.available(conn.last_balance):.2f}, under "
                                        f"${settings.carrier_low_balance:.2f}. Telnyx should have refilled it by itself before that, so the refill has probably failed: "
                                        "look at the payment method and the refill setting in Telnyx's portal. When it is used up, calls over Telnyx can stop, 911 "
                                        "included.", min(low, now)))
            open_rows = db.execute(select(MonitorProblem).where(MonitorProblem.kind.in_(("carrier_key_refused", "carrier_balance_low", "e911_lost")),
                                                                MonitorProblem.closed_at.is_(None))).scalars().all()
            wants += self._lost_911(db, {r.subject for r in open_rows if r.kind == "e911_lost"}, now)
            t = rules.track([store.problem_from_row(r) for r in open_rows], wants, now)
            changed = [store.problem_updates(p) for p in t.kept + t.cleared + t.closed]
            if changed:
                db.execute(update(MonitorProblem), changed)
            if t.opened:
                db.execute(pg_insert(MonitorProblem).values([store.problem_columns(p) for p in t.opened]))
            db.commit()

    def _lost_911(self, db: Session, open_subjects: Set[str], now: datetime) -> List[rules.Want]:
        """A want for each number of a carrier with an API that a published phone system uses for 911 (a site's 911 number, a user's caller ID, or the
        number of a second way out) and that is no longer registered for it: the carrier lost it or refused it, its site's address changed after it was
        registered, or the carrier no longer has the number. A number being registered again (`provisioning`) is no new problem, but keeps one that is open until it is registered."""
        numbers = db.execute(select(HeldNumber).where(HeldNumber.carrier.in_(PROVIDER_CARRIERS), HeldNumber.tenant_id.is_not(None),
                                                      HeldNumber.e911_status != "none").order_by(HeldNumber.number)).scalars().all()
        out: List[rules.Want] = []
        for n in numbers:
            tenant = db.get(Tenant, n.tenant_id)
            doc = self._doc(db, str(n.tenant_id))                      # the published document; None before the first publish
            second = doc is not None and any(ln.backup and ln.backup.number == n.number for ln in emergency_lines(doc))
            if tenant is None or tenant.status == "removed" or doc is None or not (second or self._uses_for_911(doc, n.number)):
                continue
            label = carrier(n.carrier).label
            ps = db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == n.tenant_id)).scalar_one()
            loc = db.get(EmergencyLocation, n.e911_location_id) if n.e911_location_id else None
            state = state_for_staff(n, address_hash(loc.address) if loc is not None else None)
            subject = f"number:{n.number}"
            why = (f"{label} no longer has the number" if n.state == "failed" else
                   "its site's 911 address changed after it was registered" if state == "stale" else
                   f"{label} does not show it registered" if state == "failed" else
                   "it is being registered again" if state == "provisioning" and subject in open_subjects else None)
            if why is not None:
                out.append(rules.Want("e911_lost", subject, f"{alerts.clean(tenant.name, 120)}: {n.number} is no longer registered for 911 ({why}), "
                                      + ("and it is the second way out for 911 in a published phone system: should the first carrier not take a 911 call, the 911 center "
                                         "would not see the right address." if second else "and a published phone system uses it for 911 calls."), min(n.checked_at or n.e911_at or now, now),
                                      tenant_id=str(n.tenant_id), instance_id=str(ps.instance_id), data={"number": n.number}))
        return out

    # ---- numbers on their way in from another provider (docs/PORTING.md: port_attention, port_not_ready, port_late) ----

    def _transfers(self, now: datetime) -> None:
        """Open and close staff's three problems about transfers. Read from what the worker last kept (app/carrier/sweep.py): nothing here asks Telnyx. One problem per
        transfer and kind while it lasts, whether NUMBER_TRANSFERS is on or not: what is under way moves either way."""
        with self.sessions() as db:
            requests = db.execute(select(PortRequest).where(or_(PortRequest.closed_at.is_(None), PortRequest.closed_at > now - ENDED_LATELY)).order_by(PortRequest.created_at)).scalars().all()
            open_rows = db.execute(select(MonitorProblem).where(MonitorProblem.kind.in_(TRANSFER_KINDS),
                                                                MonitorProblem.closed_at.is_(None))).scalars().all()
            wants = [w for r in requests for w in self._transfer(db, r, now)]
            if not wants and not open_rows:
                return
            # Closed without a word, since nothing is back to normal: the problems of one that is over for longer, of one that was canceled, and of one whose day is gone (it isn't
            # late any more because somebody refused it, not because its numbers are here).
            silent = {f"transfer:{r.id}": self._undone(db, r) for r in requests}
            t = rules.track([store.problem_from_row(r) for r in open_rows], wants, now,
                            forced={(r.kind, r.subject): "transfer over" for r in open_rows if r.kind in silent.get(r.subject, TRANSFER_KINDS)})
            changed = [store.problem_updates(p) for p in t.kept + t.cleared + t.closed]
            if changed:
                db.execute(update(MonitorProblem), changed)
            if t.opened:
                db.execute(pg_insert(MonitorProblem).values([store.problem_columns(p) for p in t.opened]))
            db.commit()

    @staticmethod
    def _undone(db: Session, r: PortRequest) -> Tuple[str, ...]:
        """The kinds of problem that ended for a transfer without having been put right: all when it was canceled; what is about its day when a number has none any more."""
        if r.state == "canceled":
            return TRANSFER_KINDS
        days = {o.id for o in ports.orders_of(db, r) if ports.moves_at(o) is not None}
        return ("port_not_ready", "port_late") if any(n.open and n.order_id not in days for n in ports.numbers_of(db, r)) else ()

    @staticmethod
    def _transfer(db: Session, r: PortRequest, now: datetime) -> List[rules.Want]:
        """What staff must hear of one transfer, each in one sentence: the organization and how many numbers, never a name or an address of the account."""
        orders, numbers = ports.orders_of(db, r), ports.numbers_of(db, r)
        tenant = db.get(Tenant, r.tenant_id)
        org, count = alerts.clean(tenant.name, 120), f"{len(numbers)} number{'' if len(numbers) == 1 else 's'}"
        out = []

        def want(kind: str, words: str, since: datetime) -> None:
            out.append(rules.Want(kind, f"transfer:{r.id}", words, min(since, now), tenant_id=str(r.tenant_id), data={"transfer": str(r.id)}))
        if r.state == "attention":
            want("port_attention", f"{org}: the transfer of {count} needs attention: {_untold(port_views.reason(r, orders) or '')}. See Platform, Transfers. If nobody corrects it "
                 "within 14 days, Telnyx ends it.", min((o.problem_since for o in orders if o.problem_since is not None), default=now))
        elif (ended := sum(n.state == "canceled" for n in numbers)) and r.submitted_at is not None and r.cancel_asked_at is None:
            which = count if ended == len(numbers) else f"{ended} of {count}"                    # (one of its orders: the others go on, or have moved)
            want("port_attention", f"{org}: the transfer of {which} was ended at Telnyx, and nobody here canceled it. The numbers stay with the old provider. See Platform, Transfers.",
                 r.closed_at or now)
        days = {o.id: at for o in orders if (at := ports.moves_at(o)) is not None}
        ours = set(db.execute(select(HeldNumber.number).where(HeldNumber.tenant_id == r.tenant_id)).scalars())      # (one given to somebody else since is theirs to use)
        near = [n for n in numbers if n.order_id in days and n.number in ours and now >= days[n.order_id] - READY_BEFORE]
        if near:
            silent, gateway = port_views.not_ringing(db, r, near), port_views.has_gateway(db, r.tenant_id)
            first = min(days[n.order_id] for n in near)
            one = len(numbers) == 1
            when = f"{('moves' if one else 'move') if first > now else 'was to move' if one else 'were to move'} on {port_rules.said_day(first)}"
            if silent:
                want("port_not_ready", f"{org}: {count} {when}, and {port_rules.listed(silent)} {'is' if len(silent) == 1 else 'are'} not in the published phone system. Calls to "
                     f"{'it' if len(silent) == 1 else 'them'} would reach nobody. Put {'it' if len(silent) == 1 else 'them'} into the phone system and publish.", first - READY_BEFORE)
            elif not gateway:
                want("port_not_ready", f"{org}: {count} {when}, and the engine has no Telnyx gateway. Calls to them would reach nobody (docs/TELNYX.md, Going live).", first - READY_BEFORE)
        late = [n for n in numbers if n.open and n.order_id in days and now >= days[n.order_id] + LATE_AFTER]
        if late:
            due = min(days[n.order_id] for n in late)
            want("port_late", f"{org}: {port_rules.listed([n.number for n in late])} should have moved on {port_rules.said_day(due)}, and Photon's Telnyx account doesn't have "
                 f"{'it' if len(late) == 1 else 'them'} in service yet. Call {'it' if len(late) == 1 else 'one'} from outside, and ask Telnyx's porting team.", due + LATE_AFTER)
        return out

    @staticmethod
    def _uses_for_911(doc: Document, number: str) -> bool:
        return any(s.emergency_number == number for s in doc.sites.values()) or any(emergency_caller_id(doc, k) == number for k in doc.users)

    def _keys_in_use(self, db: Session, ps: Optional[PhoneSystem], site_id: str) -> Set[str]:
        """The emergency address keys a site uses: in the published document (what 911 calls use now) and in the draft (an address being
        moved to, or one entered before the first publish)."""
        if ps is None:
            return set()
        draft = ps.draft if isinstance(ps.draft, Mapping) else {}
        site = (draft.get("sites") or {}).get(site_id) if isinstance(draft.get("sites"), Mapping) else None
        keys = {str(site["emergency_location"])} if isinstance(site, Mapping) and site.get("emergency_location") else set()
        doc = self._doc(db, str(ps.tenant_id))
        if doc is not None and site_id in doc.sites:
            keys.add(doc.sites[site_id].emergency_location)
        return keys

    # ---- changes that did not go through (change_stuck: no cycle owns them either) ----

    def _changes(self, now: datetime) -> None:
        """Open and close staff's problems about changes that did not go through (December audit VOX-A-3): until then only a page and a log line
        said so, while the customer read that Photon had been told. One per subject while it lasts:
        - `publish:<phone system>`: its last publish failed (and whether the version before is back on the engine), or the version that runs could
          not bring 911's records or the app's devices up to date (its note says which);
        - `live911:<phone system>` (its own kind, `emergency_read_differs`, told at once like all of 911): the read of the engine's dial plans around the
          publish of the version that runs found a way to dial 911 that does not go through PhotonVox's route, where that read only reports;
        - `held:<phone system>`: a change waits because staff hold the organization's changes (PUBLISH_HOLD): staff look whether it can wait;
        - `enrollment:<phone>`: a removal that failed, an add that failed after every try or with a sentence that names Photon (one about the
          label is the customer's to put right), or either still not done after STUCK_AFTER;
        - `gateway:<instance>`: pushes to its gateway failing for GATEWAY_AFTER (a sign-out waits there).
        Never for the demo organization, nor one the directory suspended or removed (nothing is published for it)."""
        with self.sessions() as db:
            served = {t.id: t.name for t in db.execute(select(Tenant).where(Tenant.status == "active", Tenant.demo.is_(False))).scalars()}
            systems = {p.id: p for p in db.execute(select(PhoneSystem)).scalars() if p.tenant_id in served}
            wants = self._publishes(db, served, systems, now) + self._enrollments(db, served, systems, now) + self._pushes(db, systems, now)
            open_rows = db.execute(select(MonitorProblem).where(MonitorProblem.kind.in_(("change_stuck", "emergency_read_differs")),
                                                                MonitorProblem.closed_at.is_(None))).scalars().all()
            t = rules.track([store.problem_from_row(r) for r in open_rows], wants, now)
            changed = [store.problem_updates(p) for p in t.kept + t.cleared + t.closed]
            if changed:
                db.execute(update(MonitorProblem), changed)
            if t.opened:
                db.execute(pg_insert(MonitorProblem).values([store.problem_columns(p) for p in t.opened]))
            db.commit()

    @staticmethod
    def _publishes(db: Session, served: Mapping[uuid.UUID, str], systems: Mapping[uuid.UUID, PhoneSystem], now: datetime) -> List[rules.Want]:
        out = []
        for ps in systems.values():
            q = select(PhoneSystemVersion.number, PhoneSystemVersion.error, PhoneSystemVersion.note, PhoneSystemVersion.created_at).where(
                PhoneSystemVersion.phone_system_id == ps.id)
            org, said = alerts.clean(served[ps.tenant_id], 120), None
            if ps.status == "failed" or ps.put_back:
                v = db.execute(q.where(PhoneSystemVersion.state == "failed").order_by(PhoneSystemVersion.number.desc()).limit(1)).first()
                if v is not None:
                    said = f"{org}: version {v.number} did not go to the phones: {_untold(v.error)}."
                    if ps.put_back:
                        said += (" What the engine holds now is not known. PhotonVox tries to put the version before it back by itself for a day "
                                 "(a publish or an undo settles it too).")
            else:
                v = db.execute(q.where(PhoneSystemVersion.number == ps.published_version,
                                       PhoneSystemVersion.note.contains("not updated"))).first() if ps.published_version is not None else None
                if v is not None:
                    said = f"{org}: version {v.number} is on the phones, but not everything followed it: {_untold(v.note)}. Publish again."
            if v is not None and said is not None:
                out.append(rules.Want("change_stuck", f"publish:{ps.id}", said, min(v.created_at, now), tenant_id=str(ps.tenant_id),
                                      instance_id=str(ps.instance_id), data={"version": v.number, "put_back": bool(ps.put_back)}))
            want = Outbox._live_911(db, ps, org, now)
            out += [want] if want is not None else []
            since = Outbox._waiting(db, ps) if service.held(ps) else None
            if since is not None:
                out.append(rules.Want("change_stuck", f"held:{ps.id}", f"{org}: a change is saved and waits, because staff hold this phone system's changes "
                                      "(PUBLISH_HOLD). Look whether it can wait: a wrong 911 address, for example, can't.", min(since, now),
                                      tenant_id=str(ps.tenant_id), instance_id=str(ps.instance_id)))
        return out

    @staticmethod
    def _live_911(db: Session, ps: PhoneSystem, org: str, now: datetime) -> Optional[rules.Want]:
        """What the read of the engine's own dial plans found for the version that runs, where it only reports (service._publish, `manage check-911`). A
        read that failed is in the log and in the version's check: it says nothing of 911."""
        v = db.execute(select(PhoneSystemVersion.number, PhoneSystemVersion.published_at, PhoneSystemVersion.check["live_911"].label("live")).where(
            PhoneSystemVersion.phone_system_id == ps.id, PhoneSystemVersion.number == ps.published_version)).first()
        found = [r for r in (v.live or []) if r["number"]] if v is not None else []
        now_wrong = [r for r in found if r["when"] != "before"]
        shown = now_wrong or found
        if not shown:
            return None
        numbers, first = ", ".join(dict.fromkeys(r["number"] for r in shown)), f"{shown[0]['number']}: {alerts.clean(shown[0]['got'], 300)}"
        words = (f"{org}: on the engine, {numbers} would not go through PhotonVox's emergency route since version {v.number} ({first}). The version was published all "
                 "the same. Look at the engine's dial plans now" if now_wrong else
                 f"{org}: before version {v.number} was written, PhotonVox read that {numbers} would not go through its emergency route ({first}). Read again after it, "
                 "911 is right, so LIVE_911_CHECK=block would have refused a good version. Look why before it is set")
        return rules.Want("emergency_read_differs", f"live911:{ps.id}", f"{words}. Then read again: manage check-911 {ps.tenant_id}.", min(v.published_at or now, now),
                          tenant_id=str(ps.tenant_id), instance_id=str(ps.instance_id), data={"version": v.number, "numbers": numbers})

    @staticmethod
    def _waiting(db: Session, ps: PhoneSystem) -> Optional[datetime]:
        """Since when a held phone system has a change waiting: its draft saved, or a publish refused, after its last publish (which took along what
        waited before it). The web app does not send a publish it knows is held, so the draft is what tells."""
        ran = db.execute(select(func.max(PhoneSystemVersion.published_at)).where(PhoneSystemVersion.phone_system_id == ps.id)).scalar() or ps.created_at
        refused = db.execute(select(func.min(AuditLog.at)).where(AuditLog.tenant_id == ps.tenant_id, AuditLog.action == "phone_system.publish_held",
                                                                 AuditLog.at > ran)).scalar()
        return min((t for t in (refused, ps.draft_updated_at) if t is not None and t > ran), default=None)

    @staticmethod
    def _enrollments(db: Session, served: Mapping[uuid.UUID, str], systems: Mapping[uuid.UUID, PhoneSystem], now: datetime) -> List[rules.Want]:
        last: Dict[uuid.UUID, Tuple[Enrollment, Phone]] = {}                # each phone's newest enrollment
        for e, p in db.execute(select(Enrollment, Phone).join(Phone, Phone.id == Enrollment.phone_id).where(Phone.state != "removed")
                               .order_by(Enrollment.created_at)).all():
            last[p.id] = (e, p)
        out = []
        for e, p in last.values():
            stuck = e.state == "queued" and now - e.created_at > STUCK_AFTER
            failed = e.state == "failed" and (e.kind == "remove" or e.attempts >= enroll.MAX_ATTEMPTS or re.search(r"\bPhoton\b", e.error))
            if (stuck or failed) and p.tenant_id in served and p.phone_system_id in systems:
                what = "Removing" if e.kind == "remove" else "Adding"
                why = _untold(e.error) or ("no reason was kept" if failed else "it has not finished and PhotonVox keeps trying")
                out.append(rules.Want("change_stuck", f"enrollment:{p.id}", f"{alerts.clean(served[p.tenant_id], 120)}: {what} the phone {p.mac} did not "
                                      f"go through: {why}.", min(e.created_at, now), tenant_id=str(p.tenant_id), site_id=str(p.site_id),
                                      instance_id=str(systems[p.phone_system_id].instance_id), data={"enrollment": str(e.id), "code": e.error_code}))
        return out

    def _pushes(self, db: Session, systems: Mapping[uuid.UUID, PhoneSystem], now: datetime) -> List[rules.Want]:
        """Failing since this monitor first saw it so (memory: a restart counts again): a single push that fails and goes 15 s later says nothing."""
        names = {i.id: i.name for i in db.execute(select(PbxInstance).where(PbxInstance.gateway.is_not(None))).scalars()}
        failing: Dict[uuid.UUID, List[GatewayPush]] = {}
        for g in db.execute(select(GatewayPush).where(GatewayPush.error != "").order_by(GatewayPush.phone_system_id)).scalars():
            if g.phone_system_id in systems and g.instance_id in names:
                failing.setdefault(g.instance_id, []).append(g)
        self.failing = {i: self.failing.get(i, now) for i in failing}
        return [rules.Want("change_stuck", f"gateway:{i}", f"{names[i]}: the app's gateway has not taken the latest changes of {len(gs)} phone "
                           f"system{'s' if len(gs) != 1 else ''} (a sign-out waits there too): {_untold(gs[0].error)}.", self.failing[i], instance_id=str(i),
                           data={"phone_systems": len(gs)}) for i, gs in sorted(failing.items(), key=lambda kv: names[kv[0]])
                if now - self.failing[i] >= GATEWAY_AFTER]

    # ---- 911 dialed in the app where the phone's own dialer did not open (app_dialer_failed: no cycle owns it either) ----

    def _dials(self, now: datetime) -> None:
        """Staff's problem for each 911 dial a phone reported whose own dialer could not be opened (December audit APP-7), told at once like all of 911 and
        put away an hour later: nobody can put it right after the fact, but the phone needs looking at. One that came while this monitor was stopped is
        told when it runs again, for a day. Not for the demo organization."""
        with self.sessions() as db:
            wants = []
            told = set(db.execute(select(MonitorProblem.subject).where(MonitorProblem.kind == "app_dialer_failed",
                                                                       MonitorProblem.opened_at > now - 2 * alerts.RECOVERY_LOOKBACK)).scalars())
            for e, d, org in db.execute(select(AppDeviceEvent, AppDevice, Tenant.name).join(Tenant, Tenant.id == AppDeviceEvent.tenant_id)
                                        .outerjoin(AppDevice, AppDevice.id == AppDeviceEvent.device_id)
                                        .where(AppDeviceEvent.type == "emergency_dial", AppDeviceEvent.data["outcome"].astext == "dialer_failed",
                                               AppDeviceEvent.received_at > now - alerts.RECOVERY_LOOKBACK, Tenant.demo.is_(False))).all():
                if e.received_at <= now - alerts.EMERGENCY_LOOKBACK and f"dial:{e.device_id}:{e.event_id}" in told:
                    continue
                doc = self._doc(db, str(e.tenant_id))
                user = doc.users.get(e.user_key) if doc is not None else None
                who = f"{user.name} ({user.extension})" if user is not None else e.user_key
                what = "933 (the address test)" if e.data.get("number") == "test_933" else "a test number" if e.data.get("number") == "test_number" else "911"
                phone = alerts.clean(d.model or d.label, 80) if d is not None else ""
                then = ("PhotonVox placed the call instead. Ask whether it went through, and look at that phone." if e.data.get("fallback") is True else
                        "PhotonVox did not place the call either: the app said to call from another phone. Check on the caller, and look at that phone.")
                wants.append(rules.Want("app_dialer_failed", f"dial:{e.device_id}:{e.event_id}", f"{what} was dialed in the PhotonVox app on {who}'s phone"
                                        f"{f' ({phone})' if phone else ''}, and the phone's own dialer could not be opened. {then}", min(e.at, now),
                                        tenant_id=str(e.tenant_id), site_id=str(d.site_id) if d is not None and d.site_id else None,
                                        data={"device": str(e.device_id), **e.data}))
            open_rows = db.execute(select(MonitorProblem).where(MonitorProblem.kind == "app_dialer_failed", MonitorProblem.closed_at.is_(None))).scalars().all()
            t = rules.track([store.problem_from_row(r) for r in open_rows], wants, now)
            changed = [store.problem_updates(p) for p in t.kept + t.cleared + t.closed]
            if changed:
                db.execute(update(MonitorProblem), changed)
            if t.opened:
                db.execute(pg_insert(MonitorProblem).values([store.problem_columns(p) for p in t.opened]))
            db.commit()

    # ---- the staff daily summary ----

    def _digest(self, now: datetime) -> int:
        day = now.astimezone(alerts.DIGEST_TZ).date().isoformat()
        if self.digest_day == day:
            return 0
        with self.sessions() as db:
            last = db.execute(select(func.max(AlertMail.created_at)).where(AlertMail.event == "digest")).scalar()
            if not alerts.digest_due(now, last):
                if last is not None and last.astimezone(alerts.DIGEST_TZ).date().isoformat() == day:
                    self.digest_day = day
                return 0
            demo = select(Tenant.id).where(Tenant.demo.is_(True))
            numbers = [(name, n.number, n.status) for n, name in db.execute(
                select(EmergencyNumber, Tenant.name).join(Tenant, Tenant.id == EmergencyNumber.tenant_id)
                .where(EmergencyNumber.status != "confirmed", EmergencyNumber.tenant_id.not_in(demo),
                       EmergencyNumber.number.not_in(select(HeldNumber.number).where(HeldNumber.state == "porting")))      # (still with the old provider: no 911 call shows it)
                .order_by(Tenant.name, EmergencyNumber.number)).all()]
            agents: Dict[str, int] = {}
            for devices in db.execute(select(EndpointStatus.devices).where(EndpointStatus.state != "removed",
                                                                           EndpointStatus.tenant_id.not_in(demo))).scalars():
                for d in devices or []:
                    if isinstance(d, Mapping) and d.get("class") == "unknown":
                        agents[str(d.get("ua") or "")] = agents.get(str(d.get("ua") or ""), 0) + 1
            failed = [(m.created_at, m.to_address, m.subject, m.reason or "") for m in db.execute(
                select(AlertMail).where(AlertMail.status == "failed", AlertMail.created_at >= now - timedelta(days=1))
                .order_by(AlertMail.created_at)).scalars()]
            top = sorted(agents.items(), key=lambda kv: (-kv[1], kv[0]))[:AGENTS_MAX]
            unchecked = [(name, len(not_checked(db, t))) for t, name in db.execute(
                select(Tenant.id, Tenant.name).join(PhoneSystem, PhoneSystem.tenant_id == Tenant.id)
                .where(PhoneSystem.published_version.is_not(None), Tenant.demo.is_(False)).order_by(Tenant.name)).all()]
            # (The demo's too: its numbers are fictional, but its connections are real, and would end in the middle of a demonstration.)
            tokens = db.execute(select(IntegrationToken, Tenant.name).join(Tenant, Tenant.id == IntegrationToken.tenant_id).where(
                IntegrationToken.revoked_at.is_(None), Tenant.status != "removed")
                .order_by(Tenant.name, IntegrationToken.created_at)).all()
            stages = {t.id: token_age.stage(t, now) for t, _ in tokens}
            new = any(stages[t.id] and stages[t.id] != t.staff_told for t, _ in tokens)
            subject, body, anything = alerts.summary(numbers, top, failed, now, [(name, n) for name, n in unchecked if n], unsent(db),
                                                     [(name, token_age.words(t, now)) for t, name in tokens if stages[t.id]], new,
                                                     sum(t.expires_at is None for t, _ in tokens))
            reason = (None if anything and settings.monitor_alerts != "off" and settings.ops_alert_email else
                      alerts.NOTHING if not anything else alerts.OFF if settings.monitor_alerts == "off" else alerts.NO_STAFF)
            self._record(db, [alerts.Mail("staff", "digest", (), "skipped" if reason else "queued", subject, body, settings.ops_alert_email,
                                          reason=reason)], now)
            for t, _ in tokens:                 # told only when the summary goes; one that is used again is forgotten, so staff hear of it anew
                if reason is None or not stages[t.id]:
                    t.staff_told = stages[t.id]
            db.commit()
        self.digest_day = day
        return 1

    # ---- the sender ----

    def send_due(self, now: Optional[datetime] = None, budget_s: float = SEND_BUDGET_S, monotonic: Callable[[], float] = time.monotonic) -> int:
        """Send every queued email whose time has come, one at a time, each committed as soon as it is sent. Returns how many were sent."""
        started, sent = monotonic(), 0
        tried: Set[uuid.UUID] = set()            # each email at most once per look
        self._withhold()
        while monotonic() - started < budget_s:
            at = now or self.clock()
            with self.sessions() as db:
                q = select(AlertMail).where(AlertMail.status == "queued", or_(AlertMail.next_at.is_(None), AlertMail.next_at <= at))
                if tried:
                    q = q.where(AlertMail.id.not_in(tried))
                row = db.execute(q.order_by(AlertMail.created_at, AlertMail.id).limit(1)).scalar_one_or_none()
                if row is None:
                    return sent
                tried.add(row.id)
                if row.to_person_id is not None and not self._may_receive(db, row, at):
                    row.status, row.reason = "skipped", GONE
                    db.commit()
                    continue
                to, subject, body, mid = row.to_address, row.subject, row.body, row.id
                db.commit()                     # no transaction is held while the mail service is waited on
            try:
                ref = self.deliver(to, subject, body)
            except Exception as e:  # noqa: BLE001 - one email's failure never holds back (or resends) the others
                self._failed(mid, at, e)
                continue
            with self.sessions() as db:
                values: Dict[str, Any] = ({"status": "sent", "sent_at": at, "reference": str(ref)[:200]} if ref is not None
                                          else {"status": "skipped", "reason": NO_TOKEN})
                db.execute(update(AlertMail).where(AlertMail.id == mid, AlertMail.status == "queued").values(**values))
                db.commit()
            sent += ref is not None
        return sent

    def _withhold(self) -> None:
        """The mode now, not when an email was queued: alerts switched off (the way back) send nothing more, the retries waiting included,
        and the shadow week sends Photon staff's email, and 911 email to the addresses an organization has set (alerts.direct). What is held
        back is recorded as not sent, with why."""
        mode = settings.monitor_alerts
        if mode == "on":
            return
        q = update(AlertMail).where(AlertMail.status == "queued")
        if mode == "staff":
            q = q.where(AlertMail.audience == "partner", or_(AlertMail.exempt.is_(False), AlertMail.to_person_id.is_not(None)))
        with self.sessions() as db:
            db.execute(q.values(status="skipped", reason=alerts.OFF if mode == "off" else SHADOWED))
            db.commit()

    def _failed(self, mid: uuid.UUID, at: datetime, e: BaseException) -> None:
        with self.sessions() as db:
            row = db.get(AlertMail, mid)
            row.tries += 1
            if row.tries >= (alerts.TRIES_911 if row.exempt else alerts.TRIES_MAX):
                row.status, row.reason = "failed", f"Failed {row.tries} times: {type(e).__name__}"[:200]
            else:
                row.next_at = at + timedelta(seconds=alerts.retry_wait(row.tries))
                row.reason = f"Try {row.tries} failed: {type(e).__name__}"[:200]
            log.warning("alerts: an email to %s was not sent (try %d): %s", "staff" if row.audience == "staff" else "a contact", row.tries,
                        type(e).__name__)
            db.commit()

    @staticmethod
    def _may_receive(db: Session, row: AlertMail, now: datetime) -> bool:
        """The person is still active and still has access to every organization the email is about (one email can cover several: its
        problems say which). Access that ended since the email was made stops it, also when it ended at only one of them, since the email
        tells of that one too; the others' problems still show in their pane."""
        person = db.get(Person, row.to_person_id)
        if person is None or not person.active:
            return False
        about = {row.tenant_id} if row.tenant_id is not None else set(db.execute(select(MonitorProblem.tenant_id).where(
            MonitorProblem.id.in_(list(row.problem_ids or [])), MonitorProblem.tenant_id.is_not(None))).scalars())
        reach = {a.tenant_id for a in db.execute(select(Access).where(Access.person_id == row.to_person_id)).scalars()
                 if is_active(Grant.from_row(a), now)}
        return about <= reach if about else bool(reach)

    def run(self, stop: threading.Event) -> None:
        """The sender's loop: while this monitor holds the lock, send what is due; look again every SEND_EVERY_S."""
        while not stop.is_set():
            if self.active.is_set():
                try:
                    self.send_due()
                except Exception:  # noqa: BLE001 - tried again next look  # pragma: no cover - send_due handles each email's failure
                    log.exception("alerts: the sender failed")
            stop.wait(SEND_EVERY_S)

    def start(self) -> threading.Event:
        """The sender's thread (collector.main starts it); returns the event that stops it. The thread is `self.thread`."""
        stop = threading.Event()
        self.thread = threading.Thread(target=self.run, args=(stop,), name="alert-sender", daemon=True)
        self.thread.start()
        return stop

