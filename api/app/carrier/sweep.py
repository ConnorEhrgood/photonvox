"""The worker's carrier sweep (docs/TELNYX.md), every minute: orders and 911 registrations that were left waiting are read back from Telnyx and
moved on, and once an hour each registered number is read again, so a registration Telnyx lost is noticed (`number.e911_lost`) and not only at the
next publish, and so is each number marked failed (it heals, audited, when Telnyx has it right again). It never orders, releases or registers; it may set
the connection of a number whose order completed (the one write, for a number bought and not yet on our connection). A Telnyx failure is logged by its
kind and leaves the row as it was; nothing here raises out of the job (a row that fails any other way is logged by the exception's type only, rolled
back, and skipped).

Its client never retries inside a pass (the next pass is the retry) and asks with a short timeout; no call starts after the pass's time limit. A pass
stops at the first answer that says Telnyx is not answering or has refused the key (the rows after it would only wait their turn for the same answer);
after Telnyx did not answer, the next passes do nothing for five minutes. While the connection holds the refused-key sentence, the pass makes no call
but one: a GET /balance with the key itself, at most every five minutes, which clears the sentence (and the pass goes on) when Telnyx accepts the key
again. A row Telnyx answered about with a refusal that is not about the key (a 4xx) still ages: an order or a registration waiting longer than the give-up
time is failed, and the row is marked read so a registered or failed row waits its hour. Then, once an hour, the prepaid balance is read (`_read_balance`), and last
the open transfers whose turn it is (`_transfers`; docs/PORTING.md), whether NUMBER_TRANSFERS is on or not: what is under way moves either way."""
from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Optional, Tuple

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.carrier import balance, ports, service
from app.carrier.telnyx import REFUSED_KEY, TelnyxClient, TelnyxError
from app.config import settings
from app.models import CarrierConnection, HeldNumber, utcnow

log = logging.getLogger("photonvox.carrier")
BATCH = 50
RECHECK_EVERY = timedelta(hours=1)
LATE_FOR = timedelta(days=1)          # how long an order given up on is still looked for on the account
PASS_LIMIT_S = 45.0                                      # a pass is over after this long, whatever is left waits for the next one
CALL_TIMEOUT_S = 8.0                                     # one call to Telnyx, never retried inside the pass
DOWN_PAUSE = timedelta(minutes=5)                        # after Telnyx did not answer, no pass asks again for this long
LOW_EVERY = timedelta(minutes=5)                         # while the balance is low, or could not be read: at most one read this often
PROBE_EVERY = timedelta(minutes=5)                       # while the key is refused: at most one GET /balance this often
STOP_ON = ("carrier_unreachable", "carrier_refused")     # an answer that says every row after it would fail the same way

# What the worker's one process remembers between passes (nothing is lost by a restart: the first pass simply asks again).
_state: Dict[str, Optional[datetime]] = {"paused_until": None, "probed_at": None, "balance_at": None, "transfers_paused_until": None}
_unanswered: Dict[uuid.UUID, datetime] = {}              # transfers Telnyx didn't answer about, and when: they are asked about last


def reset() -> None:
    """Forget the pause, the last probe and the last look at the balance (tests; a restart does the same)."""
    _state.update(paused_until=None, probed_at=None, balance_at=None, transfers_paused_until=None)
    _unanswered.clear()


def _paused(which: str, now: datetime) -> bool:
    until = _state[which]
    return until is not None and now < until


def _due(db: Session, now: datetime) -> list:
    """At most BATCH rows: orders in flight and 911 registrations in progress first, then the registered ones last read an hour ago or more."""
    waiting = db.execute(select(HeldNumber).where(HeldNumber.carrier == service.PROVIDER, or_(HeldNumber.state == "ordering", HeldNumber.e911_status == "provisioning"))
                         .order_by(HeldNumber.number).limit(BATCH)).scalars().all()
    room = BATCH - len(waiting)
    registered = db.execute(select(HeldNumber).where(HeldNumber.carrier == service.PROVIDER, HeldNumber.state == "active", HeldNumber.e911_status == "registered",
                                                     or_(HeldNumber.e911_at.is_(None), HeldNumber.e911_at < now - RECHECK_EVERY),
                                                     or_(HeldNumber.checked_at.is_(None), HeldNumber.checked_at < now - RECHECK_EVERY))
                            .order_by(HeldNumber.e911_at.nulls_first()).limit(room)).scalars().all() if room > 0 else []
    room -= len(registered)
    # A number marked failed that Telnyx has (a provider id): read again every hour, so a bad read or a fixed problem heals by itself. So is an order
    # given up on, for LATE_FOR: Telnyx may finish it (and bill it) after we stopped waiting.
    failed = db.execute(select(HeldNumber).where(HeldNumber.carrier == service.PROVIDER, HeldNumber.state.in_(("active", "failed")),
                                                 or_(HeldNumber.provider_ref != "", HeldNumber.ordered_at > now - LATE_FOR),
                                                 or_(HeldNumber.state == "failed", HeldNumber.e911_status == "failed"),
                                                 or_(HeldNumber.checked_at.is_(None), HeldNumber.checked_at < now - RECHECK_EVERY))
                        .order_by(HeldNumber.checked_at.nulls_first()).limit(room)).scalars().all() if room > 0 else []
    return list(waiting) + list(registered) + list(failed)


def _give_up(db: Session, row: HeldNumber, now: datetime) -> bool:
    """An order or a registration that has made no progress for half an hour is failed, in words staff can act on."""
    if row.state == "ordering" and row.ordered_at is not None and now - row.ordered_at > service.GIVE_UP:
        service._order_failed(db, row, service.SYSTEM, service.TIMEOUT)
        return True
    if row.state == "active" and row.e911_status == "provisioning" and row.e911_at is not None and now - row.e911_at > service.GIVE_UP:
        service._apply(db, row, service.SYSTEM, "failed", service.TIMEOUT)
        db.commit()
        return True
    return False


def _unlatch(db: Session, conn: CarrierConnection, factory: Optional[Callable[[str], TelnyxClient]], now: datetime) -> bool:
    """The connection holds the refused-key sentence: ask Telnyx for the balance with the key itself (at most every PROBE_EVERY), and clear the sentence
    when Telnyx accepts it. True when the key is accepted again. Only a GET: no row is read or written at Telnyx."""
    if _state["probed_at"] is not None and now - _state["probed_at"] < PROBE_EVERY:
        return False
    _state["probed_at"] = now
    client = service.make_client(conn, factory)
    client.retries, client.timeout_s = 0, CALL_TIMEOUT_S
    try:
        read = client.balance()
    except TelnyxError as e:
        log.warning("carrier sweep: the key probe failed: %s", "key refused" if e.key_refused else "no answer" if e.transient else "refused")
        return False
    service.keep_balance(conn, read, utcnow())
    db.commit()
    log.warning("carrier sweep: Telnyx accepts the key again")
    return True


def run(db: Session, factory: Optional[Callable[[str], TelnyxClient]] = None, now: Optional[datetime] = None,
        clock: Callable[[], float] = time.monotonic) -> int:
    """One pass; returns how many numbers it moved."""
    conn = db.execute(select(CarrierConnection).where(CarrierConnection.provider == service.PROVIDER)).scalar_one_or_none()
    now = now or utcnow()
    if conn is None or (_state["paused_until"] is not None and now < _state["paused_until"]):
        return 0
    if conn.last_error == REFUSED_KEY and not _unlatch(db, conn, factory, now):
        return 0
    moved, go_on = _numbers(db, conn, factory, now, clock)
    if go_on:
        _read_balance(db, conn, factory, now)
        if conn.last_error != REFUSED_KEY and not _paused("paused_until", now) and not _paused("transfers_paused_until", now):
            moved += _transfers(db, conn, factory, now, clock)
    return moved


def _transfers(db: Session, conn: CarrierConnection, factory: Optional[Callable[[str], TelnyxClient]], now: datetime, clock: Callable[[], float]) -> int:
    """The transfers whose turn it is, read at Telnyx (app/carrier/ports.py `read`): how many moved on. After everything else, so nothing about 911 waits for one; under the
    same limits, and it stops at the same answers. The five minutes after Telnyx didn't answer are the transfers' own: the numbers, and their 911, are read all the same. One that
    Telnyx doesn't answer about has its next turn after all the others, so it never keeps them from being read."""
    ids = sorted(ports.due(db, now), key=lambda i: _unanswered.get(i, datetime.min.replace(tzinfo=timezone.utc)))
    if not ids:
        return 0
    client = service.make_client(conn, factory)
    until, moved = clock() + PASS_LIMIT_S, 0
    client.retries, client.timeout_s, client.clock, client.deadline = 0, CALL_TIMEOUT_S, clock, until
    for rid in ids:
        try:
            on, code = ports.look(db, conn, client, rid, now)
        except service.CarrierError:                # staff are working on it right now: at the next pass
            continue
        except Exception as e:  # noqa: BLE001 - as in `_numbers`: the type only, and the others go on
            db.rollback()
            log.warning("carrier sweep: transfer %s: %s", rid, type(e).__name__)
            continue
        moved += on
        if code:
            log.warning("carrier sweep: transfer %s: %s", rid, code)
        _unanswered.pop(rid, None)
        if code == "carrier_unreachable":
            _state["transfers_paused_until"], _unanswered[rid] = now + DOWN_PAUSE, now
        elif code == "carrier_refused":
            _state["probed_at"] = now
        if code in STOP_ON or code == "out_of_time":
            break
    return moved


def _read_balance(db: Session, conn: CarrierConnection, factory: Optional[Callable[[str], TelnyxClient]], now: datetime) -> None:
    """The prepaid balance once an hour, and every five minutes while it is low (December audit OPS-10): the alerts' sweep tells staff
    (app/monitor/outbox.py `_carrier`). After the numbers, whose 911 comes first. Only a GET."""
    every = LOW_EVERY if balance.is_low(conn.last_balance) else RECHECK_EVERY
    asked = _state["balance_at"]
    if (settings.carrier_low_balance <= 0 or (conn.last_ok_at is not None and now - conn.last_ok_at < every)
            or (asked is not None and now - asked < LOW_EVERY)):
        return
    _state["balance_at"] = now
    client = service.make_client(conn, factory)
    client.retries, client.timeout_s = 0, CALL_TIMEOUT_S
    try:
        service.keep_balance(conn, client.balance(), now)
        db.commit()
    except TelnyxError as e:
        code = service.failure(db, conn, e).body["code"]
        log.warning("carrier sweep: the balance: %s", code)
        if code == "carrier_unreachable":
            _state["paused_until"] = now + DOWN_PAUSE
        elif code == "carrier_refused":
            _state["probed_at"] = now


def _numbers(db: Session, conn: CarrierConnection, factory: Optional[Callable[[str], TelnyxClient]], now: datetime,
             clock: Callable[[], float]) -> Tuple[int, bool]:
    """The numbers that wait or are due: how many moved, and whether Telnyx can be asked for more in this pass."""
    rows = _due(db, now)
    if not rows:
        return 0, True
    client = service.make_client(conn, factory)
    started, moved = clock(), 0
    client.retries, client.timeout_s, client.clock, client.deadline = 0, CALL_TIMEOUT_S, clock, started + PASS_LIMIT_S
    for row in rows:
        if clock() - started > PASS_LIMIT_S:
            log.warning("carrier sweep: out of time; the rest waits for the next pass")
            return moved, False
        before, number = (row.state, row.e911_status), row.number
        try:
            service.refresh(db, service.SYSTEM, number, client, conn)
        except service.CarrierError as e:           # service.failure: Telnyx's refusal or silence (already kept on the connection)
            db.rollback()
            code = e.body["code"]
            log.warning("carrier sweep: %s: %s", number, code)
            if code == "out_of_time":
                return moved, False
            if code == "carrier_unreachable":
                _state["paused_until"] = now + DOWN_PAUSE
            elif code == "carrier_refused":          # that answer is itself the latest proof about the key: the next probe is five minutes on
                _state["probed_at"] = now
            if code in STOP_ON:
                return moved, False
            if _aged(db, row, now):                 # Telnyx's refusal is about this row: it still ages, and waits its turn before it is read again
                moved += 1
            continue
        except Exception as e:  # noqa: BLE001 - one row's bug must not stop the rest, nor the worker's other jobs; the type only (a message may hold a name)
            db.rollback()
            log.warning("carrier sweep: %s: %s", number, type(e).__name__)
            continue
        if (row.state, row.e911_status) != before or _give_up(db, row, now):
            moved += 1
    return moved, True


def _aged(db: Session, row: HeldNumber, now: datetime) -> bool:
    """After a refusal about one row: give up on it when it has waited too long, and mark it read so it backs off."""
    gave_up = _give_up(db, row, now)
    row.checked_at = utcnow()
    db.commit()
    return gave_up
