"""Publishing phone systems, checking them and finding hand edits: the worker's side of Step 3 (ARCHITECTURE §5, §8). Runs in a system session.

- **publish_version:** compile the version's document, write it to its engine, record what was written (`engine_object`) and the secrets the
  engine was given (`engine_secret`, sealed), then the **post-publish check**: one synthetic call per inbound number and through the emergency
  route's selection (app/engine/fusionpbx.py `checks`). All pass: the version is ready. Any fails, or the write fails: the version is failed and
  the previous ready version is published again (or, with none, what was written is removed).
- **restore:** undo is a new version holding an earlier version's document.
- **check_drift:** what is on the engine now against what the running version wrote; a difference marks the phone system "changed" until the
  next publish puts PhotonVox's version back (decision 5).

Engines are reached through `connect(instance) -> (sqlalchemy Engine, Agent)`; tests pass their own. The monitor reaches them through
`connect_monitor(instance)` instead: its own login where one is sealed, short waits, read only, one engine connection per instance.
"""
from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import logging
import os
import socket
import threading
import time
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Callable, Collection, ContextManager, Dict, FrozenSet, Iterator, List, Mapping, Optional, Tuple

from sqlalchemy import delete, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import audit, crypto
from app.config import settings
from app.db import SystemSession
from app.compiler.compile import CompileError, Context, compile_plan
from app.document.model import PhoneSystem as Document, keep_box_numbers, with_box_numbers
from app.document.validate import emergency_caller_id
from app.engine import defaults, domains, fusionpbx, instance as instance_settings, live911, publish, upstreams, writer
from app.engine.compare import norm, stored_norm
from app.phones import rules
from app.engine.agent import Agent, HttpAgent, MonitorAgent, NoAgentError, ReadAgent
from app.speech import DEFAULT_VOICE, Speech, audio_key, file_name
from app.speech.google import GoogleSpeech
from app.carrier import PROVIDER_CARRIERS
from app.carrier.gate import backup_gates, carrier_gate
from app.models import (EmergencyLocation, EmergencyNumber, EngineObject, EngineSecret, HeldNumber, PbxInstance, Phone, PhoneSystem, PhoneSystemCarrier, PhoneSystemVersion, Site,
                        SpeechAudio, Tenant, utcnow)

Connect = Callable[[PbxInstance], Tuple[Engine, Agent]]
PageConnect = Callable[[PbxInstance], ContextManager[Tuple[Engine, ReadAgent]]]      # connect_monitor: how a page reads an engine
log = logging.getLogger("photonvox.publish")


class NoAgent:
    """An instance without vox-agent (the live engine while its domains are only adopted, decision 32): nothing to clear is fine; anything else
    the agent would do is refused with NoAgentError (a RuntimeError), and a publish that would need the cache cleared is rolled back before
    it commits (app/engine/publish.py). The monitor's `status` and `live` reads are refused the same way, so Platform reads "no agent"."""

    available = False

    def clear_cache(self, entries: Any) -> None:
        if entries:
            raise NoAgentError("this instance has no vox-agent: a change that needs the engine's cache cleared cannot be published to it yet")

    def status(self) -> Dict[str, Any]:
        raise NoAgentError("this instance has no vox-agent (status)")

    def live(self, domain_name: str) -> Dict[str, Any]:
        raise NoAgentError("this instance has no vox-agent (live)")

    def __getattr__(self, name: str) -> Any:
        def refuse(*_a: Any, **_k: Any) -> Any:
            raise NoAgentError(f"this instance has no vox-agent ({name})")
        return refuse


DB_ARGS: Dict[str, Any] = {"client_encoding": "utf8", "connect_timeout": 10, "options": "-c lock_timeout=5s",
                           "keepalives": 1, "keepalives_idle": 10, "keepalives_interval": 5, "keepalives_count": 3, "tcp_user_timeout": 30000}
DB_HOLD_S = 900                         # longer than adding a domain takes (a backup and a domain, 310 s each at most)


def connect(instance: PbxInstance) -> Tuple[Engine, Agent]:
    """The instance's engine database (as PhotonVox's adapter role) and its agent (NoAgent when the instance has none)."""
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool
    # No pool: every connection to the engine closes when it is released. The engine's roles allow 4 connections each, and a long-running worker
    # whose engines were never disposed kept idle ones open until garbage collection, filling them (found 2026-11-14: "too many connections").
    # Bounded waits (audit VOX-B-12, VOX-A-4): an unreachable engine fails in seconds and a lock is not waited on for long (the roles carry their own statement_timeout).
    # And a link that drops while a query runs ends the wait in about half a minute (keepalives, the TCP user timeout), not TCP's 15 minutes; a
    # connection still open after DB_HOLD_S is cut, whatever it waits for: one worker writes to every engine (December audit VOX-A-5).
    eng = _guard(create_engine(crypto.unseal(instance.database_url_sealed), poolclass=NullPool, connect_args=dict(DB_ARGS)),
                 str(instance.id), None, 0, DB_HOLD_S)
    a = instance.agent or {}
    if a.get("kind") != "http" or not instance.agent_secret_sealed:
        return eng, NoAgent()       # type: ignore[return-value]
    return eng, HttpAgent(a["url"], crypto.unseal(instance.agent_secret_sealed))


MONITOR_DB_CONNECT_S = 5                # the monitor's wait for an engine's database (the publish's is 10 s)
MONITOR_DB_STATEMENT_S = 10             # the engine's own limit on each statement of the monitor's (statement_timeout), whatever its role sets
MONITOR_DB_HOLD_S = 15                  # one engine connection of the monitor's, whole (a `with eng.connect()` block): past it, it is cut
MONITOR_APPLICATION = "photonvox-monitor"   # how its connections show in the engine's pg_stat_activity
monitor_log = logging.getLogger("photonvox.monitor")
# How the monitor's connections are made (connect_monitor and probe_monitor_login): read only; short waits on the server's side, which also
# ends a query whose client has gone (client_connection_check_interval: a connection the monitor cut); and libpq's keepalives and TCP user
# timeout, so a link that drops (the mgmtnet overlay) ends a wait in about 10 s, not TCP's 15 minutes or 2 hours. Every option is in
# PostgreSQL 14 and later (the engines run 18).
MONITOR_DB_ARGS: Dict[str, Any] = {
    "client_encoding": "utf8", "connect_timeout": MONITOR_DB_CONNECT_S, "application_name": MONITOR_APPLICATION,
    "options": f"-c lock_timeout=5s -c statement_timeout={MONITOR_DB_STATEMENT_S}s -c client_connection_check_interval=2s "
               "-c default_transaction_read_only=on",
    "keepalives": 1, "keepalives_idle": 5, "keepalives_interval": 2, "keepalives_count": 2, "tcp_user_timeout": 10000,
}


class EngineBusy(RuntimeError):
    """The monitor already holds its one connection to this instance's engine, and it was not given back within MONITOR_DB_CONNECT_S."""


_slots: Dict[str, threading.BoundedSemaphore] = {}
_slots_lock = threading.Lock()


def _slot(key: str) -> threading.BoundedSemaphore:
    with _slots_lock:
        return _slots.setdefault(key, threading.BoundedSemaphore(1))


class _Held:
    """One open database connection of the monitor's: the instance's slot it holds, if any, given back once however the connection closes,
    and its deadline. Past `hold_s` from its open, its socket is shut down: libpq's wait for an engine that went silent then ends at once
    with an error ("server closed the connection unexpectedly"), where TCP alone would wait minutes or hours, and SQLAlchemy closes it as
    a lost connection. The shutdown goes through a descriptor of our own on the same socket (a duplicate made at open), so it can never
    reach another socket, even after libpq has dropped its own descriptor and the number was used again; it is closed before the driver
    closes the connection."""

    def __init__(self, key: str, slot: Optional[threading.BoundedSemaphore], fd: Optional[int], hold_s: Optional[float]) -> None:
        self.key, self.slot = key, slot
        self.lock = threading.Lock()
        self.closed = self.released = self.cut = False
        self.sock: Optional[socket.socket] = None
        self.timer: Optional[threading.Timer] = None
        if fd is None or not hold_s:
            return
        try:
            self.sock = socket.socket(fileno=os.dup(fd))
        except OSError:
            return
        self.timer = threading.Timer(hold_s, self._cut, args=(hold_s,))
        self.timer.daemon = True
        self.timer.name = f"monitor db deadline {key}"
        self.timer.start()

    def _cut(self, hold_s: float) -> None:
        with self.lock:
            if self.closed or self.sock is None:
                return
            self.cut = True
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        monitor_log.warning("the engine database of %s was still busy after %g s; its connection was cut", self.key, hold_s)

    def closing(self) -> None:
        """Before the driver closes it: from now on nothing cuts it, and our own descriptor is closed."""
        with self.lock:
            self.closed = True
            if self.timer is not None:
                self.timer.cancel()
            if self.sock is not None:
                self.sock.close()
                self.sock = None

    def release(self) -> None:
        """After: the slot is free again (once)."""
        with self.lock:
            if self.released:
                return
            self.released = True
        if self.slot is not None:
            self.slot.release()


def _fileno(dbapi_connection: Any) -> Optional[int]:
    """The connection's socket (psycopg's `fileno()`), or None for a driver that has none (SQLite in the unit tests): then nothing is cut."""
    try:
        fd = dbapi_connection.fileno()
    except Exception:  # noqa: BLE001 - no socket to cut
        return None
    return fd if isinstance(fd, int) and fd >= 0 else None


def _guard(eng: Engine, key: str, slot: Optional[threading.BoundedSemaphore], wait_s: float, hold_s: Optional[float]) -> Engine:
    """Every database connection `eng` opens: first the slot, if one is given (waited for `wait_s` at most, then EngineBusy), then a _Held
    with its deadline. Closing is watched where every road to it passes, the dialect's do_close and do_terminate (SQLAlchemy's
    Pool._close_connection): a connection given back (NullPool closes it), invalidated, collected unreturned, and one stranded because a
    connect event failed after it opened (the dialect's first-connect initialize: a backend terminated or a link dropped during its first
    queries), which the pool's `close` event never sees, so a slot given back there alone stayed taken for good."""
    from sqlalchemy import event
    held: Dict[Any, _Held] = {}
    held_lock = threading.Lock()

    @event.listens_for(eng, "do_connect")
    def take(dialect: Any, _record: Any, cargs: Any, cparams: Any) -> Any:
        if slot is not None and not slot.acquire(timeout=wait_s):
            raise EngineBusy(f"the monitor already holds a connection to this engine ({key})")
        try:
            conn = dialect.connect(*cargs, **cparams)
        except BaseException:
            if slot is not None:
                slot.release()
            raise
        h = _Held(key, slot, _fileno(conn), hold_s)
        with held_lock:
            held[conn] = h
        return conn

    def watch(original: Callable[[Any], None]) -> Callable[[Any], None]:
        def close(dbapi_connection: Any) -> None:
            with held_lock:                          # do_terminate may call do_close: the outer call finds it, the inner nothing
                h = held.pop(dbapi_connection, None)
            if h is not None:
                h.closing()
            try:
                original(dbapi_connection)
            finally:
                if h is not None:
                    h.release()
        return close

    d = eng.dialect
    d.do_close, d.do_terminate = watch(d.do_close), watch(d.do_terminate)       # type: ignore[method-assign]
    return eng


def one_connection(eng: Engine, key: str, wait_s: float = MONITOR_DB_CONNECT_S, hold_s: Optional[float] = None) -> Engine:
    """Hold `eng` to one database connection at a time for `key` (an instance), however many engines this process makes for it: a connection
    is opened only once the instance's slot is free (waited for `wait_s` at most, then EngineBusy), and the slot is given back when that
    connection closes, by whatever road (`_guard`), or when it could not be opened. With `hold_s`, a connection still open that long after
    it opened is cut (`_Held`)."""
    return _guard(eng, key, _slot(key), wait_s, hold_s)


@contextlib.contextmanager
def connect_monitor(instance: PbxInstance) -> Iterator[Tuple[Engine, ReadAgent]]:
    """The instance's engine and agent as the monitor uses them (docs/STEP5-PLAN.md §3.2, decision 3), for one round of its reads:
    - the database as `monitor_database_url_sealed` (photonvox_ro, its own connection budget) where one is sealed, else the instance's normal
      login, made as MONITOR_DB_ARGS says: read only (`default_transaction_read_only`), 5 s to connect, no lock waited on for long, each
      statement limited to MONITOR_DB_STATEMENT_S by the engine whatever the role sets, and libpq's keepalives; no pool, and **one
      connection per instance** in this process at a time (`one_connection`); each connection cut if still open MONITOR_DB_HOLD_S after it
      opened, so a silent engine database holds the monitor that long at most (keep each `with eng.connect()` block to a few short reads,
      and never read the agent inside one); disposed when the block ends;
    - its vox-agent as a MonitorAgent (`status` and `live` only, 10 s for a whole read, 5 s of it to connect; never the publish's 310 s), or
      NoAgent, whose reads raise NoAgentError."""
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool
    sealed = instance.monitor_database_url_sealed or instance.database_url_sealed
    eng = one_connection(create_engine(crypto.unseal(sealed), poolclass=NullPool, connect_args=dict(MONITOR_DB_ARGS)),
                         str(instance.id), MONITOR_DB_CONNECT_S, MONITOR_DB_HOLD_S)
    a = instance.agent or {}
    agent: ReadAgent = MonitorAgent(a["url"], crypto.unseal(instance.agent_secret_sealed)) \
        if a.get("kind") == "http" and instance.agent_secret_sealed else NoAgent()
    try:
        yield eng, agent
    finally:
        eng.dispose()


def probe_monitor_login(url: str) -> None:
    """Prove a monitoring login before it is kept (`manage set-monitor-db`): it connects as the monitor does (MONITOR_DB_ARGS, and cut after
    MONITOR_DB_HOLD_S) and reads what the monitor reads (FusionPBX's extensions and call records). Raises on any failure; the caller says
    only its kind, since a message may hold the URL."""
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool
    eng = _guard(create_engine(url, poolclass=NullPool, connect_args=dict(MONITOR_DB_ARGS)), "a monitoring login being proved", None, 0,
                 MONITOR_DB_HOLD_S)
    try:
        with eng.connect() as conn:
            conn.execute(text("select 1 from v_extensions limit 1")).all()
            conn.execute(text("select 1 from v_xml_cdr limit 1")).all()
    finally:
        eng.dispose()


def apply_instance(instance: PbxInstance, connect: Connect = connect) -> Dict[str, Any]:
    """Put the instance's own settings on its engine: its upstreams (gateways and providers entries) and its outgoing mail, in one transaction,
    then have vox-agent clear the cache, stop removed gateways, rescan and reload the access lists. An instance whose upstreams are its own,
    hand-built (the live engine, decision 32), has nothing to apply: refused, so its gateways are never touched."""
    if not instance.upstreams:
        raise ValueError(f"instance {instance.name}: its upstreams are its own (hand-built); PhotonVox applies nothing to it")
    eng, agent = connect(instance)
    with eng.begin() as conn:
        up = upstreams.write_upstreams(conn, str(instance.id), instance.hostname,
                                       [upstreams.Upstream(u["key"], u["proxy"], tuple(u["addresses"])) for u in instance.upstreams])
        if instance.email.get("host"):
            instance_settings.write_email(conn, str(instance.id), instance.email, crypto.unseal(instance.email_password_sealed)
                                          if instance.email_password_sealed else "")
    agent.clear_cache(up["cache"])
    agent.rescan(up["rescan"], up["kill"])
    agent.reload_acl()
    return {"gateways": sorted(up["gateways"]), "removed": len(up["kill"]), "email": bool(instance.email.get("host"))}


def serves_apps(instance: PbxInstance) -> bool:
    """Whether the instance's engine serves the PhotonVox app: it has a gateway (`pbx_instance.gateway`, migration 0011, set by `manage
    set-gateway` once the gateway and the `apps` profile are installed: docs/A1-PLAN.md §8.1, §8.6, §12). Only then can where calls ring be
    changed (D10), and only then can a device enroll on its lines (app/devices.py). No instance has one until an operator sets it, so A1
    lands dormant: every user's calls ring everywhere."""
    return bool(instance.gateway)


def applied_carrier(override: Optional[PhoneSystemCarrier]) -> Optional[Dict[str, Any]]:
    """The carrier override as a version keeps it (`phone_system_version.carrier`): what its routes were built from."""
    if override is None:
        return None
    return {"provider": override.provider, "routing": {k: list(v) for k, v in override.routing.items()}, "emergency_gateway": override.emergency_gateway}


def context(db: Session, ps: PhoneSystem, instance: PbxInstance, enforce_gate: bool = True, running: Optional[PhoneSystemVersion] = None) -> Context:
    """What the compiler needs from outside the document: the sites' time zones (the directory copy), the validated emergency locations, the
    instance's upstreams in Photon's order and 911's upstream, and whether its engine serves the PhotonVox app.

    The carrier's proofs (the gate) are for what is about to be published, never for a version that already runs: a caller that rebuilds a RUNNING
    version (the drift check, the put-back after a failed publish) passes `enforce_gate=False` and `running=` that version, and then gets the routes the
    version was published under (`running.carrier`), not the override as it is now (it may not be published yet, or may have been cleared)."""
    rows = db.execute(select(HeldNumber.number, HeldNumber.carrier, HeldNumber.state).where(HeldNumber.tenant_id == ps.tenant_id)).all()
    held = [(n, c) for n, c, _ in rows]
    sites = db.execute(select(Site).where(Site.tenant_id == ps.tenant_id)).scalars().all()
    locs = db.execute(select(EmergencyLocation).where(EmergencyLocation.tenant_id == ps.tenant_id, EmergencyLocation.status == "validated")).scalars()
    validated: Dict[str, set] = {}
    for loc in locs:
        validated.setdefault(str(loc.site_id), set()).add(loc.key)
    assigned = {n for n, _ in held}
    routing, emergency, gate = dict(instance.routing or {}), instance.emergency_upstream, None
    override = db.get(PhoneSystemCarrier, ps.tenant_id) if running is None else None
    applied = applied_carrier(override) if running is None else running.carrier
    if applied is not None:
        # This phone system goes out through a carrier's own routes (docs/TELNYX.md): its gateways and 911's, and the proofs that carrier needs.
        routing, emergency = {k: list(v) for k, v in applied["routing"].items()}, applied["emergency_gateway"]
        gate = carrier_gate(db, ps, instance, applied)
    enforced = enforce_gate and running is None
    # Not a taken-over phone system (its 911 is Photon's by hand), a simulated engine's, nor one on a carrier with an API (its own gate asks more).
    first = enforced and settings.confirms_911_first and ps.adoption is None and not instance.simulated and applied is None
    return Context(domain=ps.domain_name, timezones={str(s.id): s.timezone for s in sites}, upstreams=routing,
                   emergency_gateway=emergency, validated_locations=validated, assigned_numbers=assigned,
                   adopted=ps.adoption is not None, dial_formats=dict(instance.dial_formats or {}), apps=serves_apps(instance), carrier_gate=gate,
                   applied_carrier=applied, enforce_carrier=enforced, unconfirmed_911=_unconfirmed_911(db, ps, held) if first else frozenset(), provider_held=frozenset(n for n, c in held if c in PROVIDER_CARRIERS),
                   porting=frozenset(n for n, _, state in rows if state == "porting"),
                   backup_gates=backup_gates(db, ps, instance, (c for _, c in held)) if enforced else {}, backup_after_s=settings.emergency_backup_after_s)


def _unconfirmed_911(db: Session, ps: PhoneSystem, held: Collection[Any]) -> FrozenSet[str]:
    """The organization's numbers of a carrier without an API that this carrier never confirmed a 911 address for, at any address (after a first
    confirmation a move is published at once, decision 31), and that no published version used for 911 before."""
    confirmed = set(db.execute(select(EmergencyNumber.number).where(EmergencyNumber.tenant_id == ps.tenant_id,
                                                                    EmergencyNumber.confirmed_location_id.is_not(None))).scalars())
    left = {n for n, carrier in held if carrier not in PROVIDER_CARRIERS} - confirmed
    if left:
        # Newest first, and only as far as needed. A version from before a rule of the document was tightened is read as it is stored: it must not stop
        # this phone system's pages and publishes.
        for raw in db.execute(select(PhoneSystemVersion.document).where(PhoneSystemVersion.phone_system_id == ps.id, PhoneSystemVersion.state.in_(
                ("ready", "superseded"))).order_by(PhoneSystemVersion.number.desc())).scalars():
            try:
                doc = Document.model_validate(raw)
                left -= {s.emergency_number for s in doc.sites.values()} | {emergency_caller_id(doc, k) for k in doc.users}
            except (ValueError, KeyError):
                left -= {x.get("emergency_number") for x in (raw.get("sites") or {}).values()} | {x.get("caller_id") for x in (raw.get("users") or {}).values()}
            if not left:
                break
    return frozenset(left)


def get_speech() -> Optional[Speech]:
    """The text-to-speech provider (decision 30), or None when none is configured (menus then answer without a spoken greeting)."""
    return GoogleSpeech(settings.google_tts_api_key) if settings.google_tts_api_key else None


def adoption(ps: PhoneSystem) -> Optional[fusionpbx.Adoption]:
    a = ps.adoption
    if not a:
        return None
    return fusionpbx.Adoption(objects={k: [tuple(x) for x in v] for k, v in a["objects"].items()}, rows=a["rows"], ids=a["ids"],
                              meanings=a["meanings"], fresh=a.get("fresh") or {}, retire=list(a.get("retire") or []),
                              retired_rows=a.get("retired_rows") or {}, kept=a.get("kept") or {})


def gateways(instance: PbxInstance) -> Dict[str, str]:
    """The engine's carrier gateways, key -> id: PhotonVox's upstreams, and the engine's own by their ids (decision 32). Each engine has its own ids for
    the same keys, so one plan is built for any engine that has them."""
    out = {u["key"]: upstreams.gateway_uuid(str(instance.id), u["key"]) for u in instance.upstreams}
    out.update(instance.own_gateways or {})
    return out


def target(ps: PhoneSystem, instance: PbxInstance, speech_on: bool = False) -> fusionpbx.Target:
    return fusionpbx.Target(str(ps.id), str(ps.domain_uuid), gateways(instance), speech_on, adoption(ps))


NOT_SPOKEN = "a new greeting could not be spoken right now. Nothing on the phones was touched. Try again in a few minutes"


def _greetings(plan: Mapping[str, Any]) -> Tuple[str, List[str]]:
    """(the voice, the texts to speak): a recording already on the engine is not spoken."""
    return plan.get("voice", DEFAULT_VOICE), [m["greeting"] for m in plan["ivr_menus"] if not m["greeting"].startswith("recording:")]


def speak(plan: Mapping[str, Any]) -> bool:
    """Every greeting of the plan spoken and kept, so the publish that follows only copies files: asked before a version is queued and again before
    the engine is touched (December audit VOX-A-14: a speech service that was down failed a publish halfway, with every other change in it). In a
    session of its own: the same words in the same voice are paid for once, whatever becomes of the publish. False when one could not be spoken."""
    provider = get_speech()
    voice, texts = _greetings(plan)
    if provider is None:
        return True
    with SystemSession() as s:
        try:
            for text_ in texts:
                key = audio_key(text_, voice)
                if s.get(SpeechAudio, key) is None:
                    s.execute(pg_insert(SpeechAudio).values(key=key, voice=voice, characters=len(text_), audio=provider.synthesize(text_, voice))
                              .on_conflict_do_nothing(index_elements=["key"]))
                    s.commit()
        except Exception as e:  # noqa: BLE001 - the provider, its key or the way to it
            log.warning("a greeting could not be spoken: %s: %s", type(e).__name__, e)
            return False
    return True


def _put_greetings(db: Session, agent: Agent, plan: Mapping[str, Any]) -> None:
    """The greetings' files on the engine, from what `speak` kept."""
    voice, texts = _greetings(plan)
    for text_ in texts:
        agent.put_sound(plan["domain"], file_name(text_, voice), db.get(SpeechAudio, audio_key(text_, voice)).audio)


def manifest(db: Session, ps: PhoneSystem) -> List[Dict[str, str]]:
    rows = db.execute(select(EngineObject).where(EngineObject.phone_system_id == ps.id)).scalars()
    return [{"table": r.table_name, "uuid": str(r.object_uuid), "hash": r.hash, **({"managed": r.managed} if r.managed else {})} for r in rows]


def _record(db: Session, ps: PhoneSystem, res: writer.Result) -> None:
    db.execute(delete(EngineObject).where(EngineObject.phone_system_id == ps.id))
    for m in res.manifest:
        db.add(EngineObject(phone_system_id=ps.id, table_name=m["table"], object_uuid=uuid.UUID(m["uuid"]), tenant_id=ps.tenant_id, hash=m["hash"],
                            managed=m.get("managed")))
    for label, value in res.new_secrets.items():
        db.merge(EngineSecret(phone_system_id=ps.id, label=label, tenant_id=ps.tenant_id, sealed=crypto.seal(value)))


def run_checks(agent: Agent, plan: Mapping[str, Any], t: fusionpbx.Target) -> List[Dict[str, Any]]:
    out = []
    for c in fusionpbx.checks(plan, t):
        got = agent.check(c["kind"], c.get("dial", c["number"]), plan["domain"], t.domain_uuid, uuid.uuid4().hex)
        out.append({**c, "got": got, "ok": got in c["expect"]})
    return out


emergency_live = live911.read          # (a name of this module's own: the publish calls it, and the tests replace it for a history that predates it)


def _write(db: Session, ps: PhoneSystem, instance: PbxInstance, plan: Optional[Mapping[str, Any]], eng: Engine, agent: Agent) -> writer.Result:
    """Write a plan (or, with None, remove everything this phone system wrote) and record what is now on the engine. Greetings are spoken and
    put on the engine first, so no menu ever names a file that is not there; the domain itself is there before them (a new phone system's domain is
    added first: vox-agent takes a sound only for a domain it manages)."""
    provider = get_speech()
    t = target(ps, instance, provider is not None)
    if plan is not None and provider is not None and plan["ivr_menus"]:
        if not speak(plan):                            # (kept already, but for a put-back or an operator's command on an empty cache)
            raise RuntimeError("a greeting could not be spoken")
        publish.ensure_domain(eng, agent, plan, t)
        _put_greetings(db, agent, plan)

    def written(res: writer.Result) -> None:
        # Recorded and committed the moment the engine has it, before the cache clear can fail (audit VOX-B-5).
        _record(db, ps, res)
        db.commit()
    if plan is None:
        with eng.begin() as conn:
            res = writer.write(conn, fusionpbx.Build(), t.domain_uuid, manifest(db, ps))
        written(res)
        agent.clear_cache(res.cache)
    else:
        res = publish.publish(eng, agent, plan, t, manifest(db, ps), written)
    return res


def remove(db: Session, ps: PhoneSystem, instance: PbxInstance, connect: Connect = connect) -> int:
    """Everything this phone system wrote, removed from its engine; returns how many rows went. The domain's own row stays (the adapter may not
    delete a domain), empty. For the demo's removal only (app.manage): a customer's phone system is never removed this way."""
    eng, agent = connect(instance)
    try:
        return _write(db, ps, instance, None, eng, agent).removed
    finally:
        eng.dispose()


HELD = ("Photon is preparing maintenance on this phone system. Your changes are saved and go live after it. Until then the phones keep working as they "
        "do now. If a change can't wait (a wrong 911 address, for example), contact Photon.")


def held(ps: PhoneSystem) -> bool:
    """Whether staff hold this organization's changes (PUBLISH_HOLD, app/config.py). It stops every publish, whoever asks (the API refuses to queue one;
    `publish_version` refuses one that is queued already, by the version before this one too), and the operator's commands that write to the engine
    (app/manage.py ENGINE_WRITES). It does not stop what keeps a customer safe: a put-back that is due (only a publish that was let through leaves
    one), a removed phone's new password (app/phones/retire.py), an app device's sign-out, reads and the monitor."""
    return ps.tenant_id in settings.held_organizations


def publish_version(db: Session, version_id: uuid.UUID, connect: Connect = connect) -> str:
    """Publish one queued version; returns its final state. Commits as it goes, so a crash leaves an honest record."""
    v = db.get(PhoneSystemVersion, version_id)
    ps = db.get(PhoneSystem, v.phone_system_id)
    if held(ps):
        # Nothing is built, read or written. The phone system's own state stays as it was: what runs is untouched, and the draft holds the change. Only a
        # version still queued: the command staff let through (its own setting, `-e PUBLISH_HOLD=`) queues one too, and publishes it by itself.
        if not db.execute(update(PhoneSystemVersion).where(PhoneSystemVersion.id == v.id, PhoneSystemVersion.state == "queued")
                          .values(state="failed", error=f"not published: {HELD}")).rowcount:
            db.rollback()
            return v.state
        audit.record(db, actor_id=v.created_by, actor_label=v.created_by_label or "PhotonVox", actor_source="direct", action="phone_system.publish_held",
                     tenant_id=ps.tenant_id, target_type="phone_system", target_id=ps.id, version=v.number)
        db.commit()
        return "failed"
    v.state, ps.status = "publishing", "publishing"
    db.commit()
    try:
        return _publish(db, ps, v, connect)
    except Exception as e:  # noqa: BLE001 - whatever fails before the engine is reached (a stored document, a key, a connection) is recorded
        # (audit VOX-A-3): a version never stays "publishing" while this process lives.
        db.rollback()
        log.warning("publish of %s version %s failed before reaching the engine: %s: %s", ps.id, v.number, type(e).__name__, e)
        return _fail(db, ps, v, f"publish failed: PhotonVox could not prepare it ({settings.photon_told})", None)


def lock(db: Session, ps: PhoneSystem) -> PhoneSystem:
    """The phone system's row, locked until the transaction ends, read again. A publish holds it from before it builds until the engine's
    write is recorded; the operator's commands that change the adoption (import-routes, protect-apply, readopt, watch-outside) take it before
    they check nothing is in flight: so a publish never builds from an adoption that one of them is changing, nor records a manifest that
    contradicts it (an import-routes-undo during a publish)."""
    return db.execute(select(PhoneSystem).where(PhoneSystem.id == ps.id).with_for_update(key_share=True)
                      .execution_options(populate_existing=True)).scalar_one()


def dropped_refusal(db: Session, ps: PhoneSystem, doc: Document, connect: Connect, instance: Optional[PbxInstance] = None) -> Optional[rules.Refusal]:
    """Whether a document that no longer has some user the live version has may go to the phones: publishing it deletes their extension and voicemail box, so
    never while a phone is on them (it would stop registering) and never while their box holds messages. A removal on the Users page only edits the draft, so
    this is asked again here, at the publish (the request that queues it and the worker that writes it), not only when Remove was pressed. A phone that is
    being removed (with its user, or alone) does not hold them."""
    live = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                       PhoneSystemVersion.number == ps.published_version)).scalar_one_or_none()
    gone = {k: u for k, u in ((live.document if live else None) or {}).get("users", {}).items() if k not in doc.users}
    if not gone:
        return None
    from app.phones import enroll       # (enroll imports this module)
    held = {k for (k,) in db.execute(select(Phone.user_key).where(Phone.phone_system_id == ps.id, Phone.user_key.in_(list(gone)),
                                                                 Phone.state.notin_(("removed", "removing"))))}
    for key, user in gone.items():
        found = rules.dropped_user_refusal(user["name"], key in held, None if key in held else enroll.voicemail_messages(db, ps, user["extension"], connect, instance))
        if found:
            return found
    return None


def _publish(db: Session, ps: PhoneSystem, v: PhoneSystemVersion, connect: Connect) -> str:
    ps = lock(db, ps)
    instance = db.get(PbxInstance, ps.instance_id)
    tenant = db.get(Tenant, ps.tenant_id)
    if bool(tenant is not None and tenant.demo) != bool(instance.simulated):
        # Never a demo on a live engine, never a customer on a simulated one (docs/DEMO.md): refused before anything is compiled or connected.
        return _fail(db, ps, v, "not publishable: a demo organization is published only to a simulated engine, and a simulated engine takes only "
                     "demo organizations", None)
    ctx = context(db, ps, instance)
    try:
        plan = compile_plan(Document.model_validate(v.document), ctx)
    except CompileError as e:
        return _fail(db, ps, v, f"not publishable: {e}", None)
    v.carrier = ctx.applied_carrier        # the override this very compile used (read once): what this version's routes are built from, and what the drift check rebuilds from
    refused = dropped_refusal(db, ps, Document.model_validate(v.document), connect, instance)
    if refused:
        return _fail(db, ps, v, f"not publishable: {refused[2]}", None)
    if not speak(plan):
        return _fail(db, ps, v, f"not publishable: {NOT_SPOKEN}", None)
    eng, agent = connect(instance)
    guarded = bool(plan.get("adopted") and plan.get("protected"))
    # 911 is read for every phone system whose emergency route is PhotonVox's (one taken over and not protected yet keeps its hand-built 911), unless it
    # has nobody who could dial. One PhotonVox built is only reported on until LIVE_911_CHECK=block (December audit VOX-B-15).
    reads = guarded or bool(not plan.get("adopted") and plan["extensions"])
    blocks = guarded or settings.live_911_check == "block"
    report: List[Dict[str, Any]] = []
    if reads and (guarded or ps.published_version is not None):       # (a domain PhotonVox builds is not on the engine before its first publish)
        # The read of the engine's own dial plans, before anything is written: on the rows the write would leave there. A version that would
        # leave 911 with a dial plan other than PhotonVox's emergency route (Emergency-911 still on, a hand-built dial plan ahead of it) is
        # refused with the engine untouched: no write, no cache clear, nothing to put back.
        try:
            t = target(ps, instance, get_speech() is not None)
            early = emergency_live(eng, plan, t, live911.written(plan, t, manifest(db, ps)))
        except Exception as e:  # noqa: BLE001 - the engine could not be read: nothing has been written
            if not blocks:
                early = _unread(ps, v, "before", e)
            else:
                db.rollback()
                log.warning("the 911 read before publishing %s version %s failed: %s: %s", ps.id, v.number, type(e).__name__, e)
                return _fail(db, ps, v, _plain(e), None)
        if not blocks:
            report += _differs(early, "before")
        elif not all(r["ok"] for r in early):
            bad = [r for r in early if not r["ok"]]
            v.check = {"results": early, "at": utcnow().isoformat()}
            return _fail(db, ps, v, f"{len(bad)} of {len(early)} checks failed; the first: {bad[0]['kind']} {bad[0]['number']}; "
                         "refused before anything was written to the engine", None)
    try:
        _write(db, ps, instance, plan, eng, agent)
        db.commit()
        # An adopted domain has none of PhotonVox's check gates (decision 32): its first publish is proven by the compare and by test calls.
        t = target(ps, instance, get_speech() is not None)
        results = [] if plan.get("adopted") and not plan.get("protected") else run_checks(agent, plan, t) + fusionpbx.emergency_read(plan, t)
        if reads and blocks:
            results += emergency_live(eng, plan, t)         # read again from the engine as written: the proof is what the engine holds
        elif reads:
            try:
                report += _differs(emergency_live(eng, plan, t), "after")
            except Exception as e:  # noqa: BLE001 - a read that only reports never fails a publish
                report += _differs(_unread(ps, v, "after", e), "after")
    except Exception as e:  # noqa: BLE001 - the engine refused or failed: record it, put the previous version back
        db.rollback()
        # The details (SQL, addresses) go to the log for Photon staff; integrators read a sentence (security review L4).
        log.warning("publish of %s version %s failed: %s: %s", ps.id, v.number, type(e).__name__, e)
        return _fail(db, ps, v, _plain(e), (eng, agent))
    v.check = {"results": results, "at": utcnow().isoformat(), **({"live_911": report} if report else {})}
    if report:
        log.warning("911 on %s after version %s: %s", ps.id, v.number, report)
    if not all(r["ok"] for r in results):
        bad = [r for r in results if not r["ok"]]
        return _fail(db, ps, v, f"{len(bad)} of {len(results)} checks failed; the first: {bad[0]['kind']} {bad[0]['number']}", (eng, agent))
    users = Document.model_validate(v.document).users
    if any(u.ring != "everywhere" for u in users.values()) and not _still_serves_apps(db, instance):
        return _fail(db, ps, v, "not publishable: the app's gateway was turned off while this version was being published, so where calls "
                     "ring can't be changed on this phone system now", (eng, agent))
    for old in db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id, PhoneSystemVersion.state == "ready")).scalars():
        old.state = "superseded"
    v.state, v.error, v.published_at = "ready", "", utcnow()
    ps.published_version, ps.status, ps.drift, ps.put_back = v.number, "ready", {}, None
    _app_devices(db, ps, v, users)
    from app.emergency import sync_numbers, sync_provider_numbers     # 911 registrations follow what is published (decision 31)
    try:
        if plan.get("adopted"):
            raise _Kept()           # an adopted domain's 911 stays hand-built: no registrations or carrier requests until the protections version
        if instance.simulated or (tenant is not None and tenant.demo):
            raise _Kept()           # a demo's numbers are fictional: never registered, never sent to a carrier (docs/DEMO.md; audit DEMO-1)
        with db.begin_nested():
            sync_numbers(db, ps, v.document)
            for provider in sorted(PROVIDER_CARRIERS):
                sync_provider_numbers(db, ps, v.document, provider)
    except _Kept:
        pass
    except Exception:  # noqa: BLE001 - the engine is published; a 911 bookkeeping error must not leave it "publishing"
        log.exception("911 registrations for %s not updated", ps.id)
        v.note = (v.note + "; " if v.note else "") + f"911 registrations not updated ({settings.photon_told})"
    audit.record(db, actor_id=v.created_by, actor_label=v.created_by_label or "PhotonVox", actor_source="direct", action="phone_system.published",
                 tenant_id=ps.tenant_id, target_type="phone_system", target_id=ps.id, version=v.number, checks=len(results))
    db.commit()
    return "ready"


UNREAD = "the engine's dial plans could not be read"


def _unread(ps: PhoneSystem, v: PhoneSystemVersion, when: str, e: Exception) -> List[Dict[str, Any]]:
    log.warning("the 911 read %s publishing %s version %s failed (it only reports): %s: %s", when, ps.id, v.number, type(e).__name__, e)
    return [{"number": "", "got": UNREAD, "ok": False}]


def _differs(read: List[Dict[str, Any]], when: str) -> List[Dict[str, Any]]:
    """The forms of 911 and 933 a read that only reports found going elsewhere, as the version keeps them for staff."""
    return [{"when": when, "number": r["number"], "got": r["got"]} for r in read if not r["ok"]]


def check_911(db: Session, ps: PhoneSystem, connect: Connect = connect) -> Dict[str, Any]:
    """911 and 933 as the engine's own dial plans take them now, for the version that runs (`manage check-911`; reads only). Where the read only reports,
    what the version keeps for staff follows it, so a problem put right on the engine closes without a publish."""
    v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id, PhoneSystemVersion.number == ps.published_version)).scalar_one()
    instance = db.get(PbxInstance, ps.instance_id)
    plan = compile_plan(Document.model_validate(v.document), context(db, ps, instance, enforce_gate=False, running=v))
    if plan.get("adopted") and not plan.get("protected"):
        return {"version": v.number, "read": False, "why": "taken over and not protected yet: its 911 is hand-built", "differs": []}
    if not plan["extensions"]:
        return {"version": v.number, "read": False, "why": "it has no extension: nobody could dial", "differs": []}
    eng, _agent = connect(instance)
    try:
        found = _differs(emergency_live(eng, plan, target(ps, instance, get_speech() is not None)), "now")
    finally:
        eng.dispose()
    if not plan.get("adopted"):
        v.check = {**{k: x for k, x in (v.check or {}).items() if k != "live_911"}, **({"live_911": found} if found else {})}
        db.commit()
    return {"version": v.number, "read": True, "differs": found}


class _Kept(Exception):
    pass


def _still_serves_apps(db: Session, instance: PbxInstance) -> bool:
    """Whether the engine still serves the app as a version that rings someone only on the app or only on the desk completes (it was compiled
    while it did). The instance's row is read afresh and held (FOR SHARE) until this publish commits; `manage set-gateway … off` locks it
    (FOR UPDATE) before it reads what is published, so either it sees this version ready and refuses, or this sees the gateway gone and the
    version fails, the previous one put back (docs/A1-PLAN.md P3)."""
    fresh = db.execute(select(PbxInstance).where(PbxInstance.id == instance.id).with_for_update(read=True)
                       .execution_options(populate_existing=True)).scalar_one()
    return serves_apps(fresh)


def _app_devices(db: Session, ps: PhoneSystem, v: PhoneSystemVersion, users: Optional[Mapping[str, Any]]) -> None:
    """The PhotonVox app follows what is on the engine (docs/A1-PLAN.md §8.5): with `users` (a version now published), a user gone loses their
    link, devices and codes; either way the phone system is due for its gateway. A failure here never undoes a publish the engine holds:
    the registry carries no device whose user is not published anyway (app/gateway/registry.py), and the sweep pushes within minutes."""
    from app.gateway import hooks, sync as gateway
    try:
        with db.begin_nested():
            if users is None:
                gateway.bump(db, ps.id)
            else:
                hooks.after_publish(db, ps, users)
    except Exception:  # noqa: BLE001
        log.exception("the app's devices of %s were not brought up to date after version %s", ps.id, v.number)
        v.note = ((v.note + "; " if v.note else "") + f"app devices not updated ({settings.photon_told})")[-200:]


def _restore(db: Session, ps: PhoneSystem, engine: Tuple[Engine, Agent]) -> str:
    """The version that runs written to the engine again (or, with none, everything PhotonVox wrote there removed); returns what was done, in
    the words a failed version's error keeps. Raises whatever the engine does."""
    previous = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id, PhoneSystemVersion.state == "ready")
                          .order_by(PhoneSystemVersion.number.desc())).scalars().first()
    instance = db.get(PbxInstance, ps.instance_id)
    plan = (compile_plan(Document.model_validate(previous.document), context(db, ps, instance, enforce_gate=False, running=previous))
            if previous else None)
    _write(db, ps, instance, plan, *engine)
    return f"version {previous.number} restored" if previous else "removed what it had written"


def _fail(db: Session, ps: PhoneSystem, v: PhoneSystemVersion, error: str, engine: Optional[Tuple[Engine, Agent]]) -> str:
    restored = ""
    if engine is not None:
        try:
            restored = _restore(db, ps, engine)
            ps.put_back = None
        except Exception as e:  # noqa: BLE001
            db.rollback()       # (this also discards anything set on the rows above; the outcome is set below, after it)
            log.warning("restoring %s after a failed publish failed too: %s: %s", ps.id, type(e).__name__, e)
            restored = f"{NOT_PUT_BACK} ({settings.photon_told})"
            ps.put_back = {"version": v.number, "since": utcnow().isoformat(), "tries": 0,
                           "next_at": (utcnow() + timedelta(seconds=PUT_BACK_FIRST_S)).isoformat()}
    v.state, v.error, ps.status = "failed", f"{error}; {restored}" if restored else error, "failed"
    if engine is not None:
        ps.drift = {}                # what the last check found is not what the engine holds now
        # The engine was written and put back: extensions written again have new SIP passwords (app/engine/writer.py), so the gateway's
        # credentials follow (docs/A1-PLAN.md §8.5). The published version, and so its users, did not change.
        _app_devices(db, ps, v, None)
    audit.record(db, actor_id=v.created_by, actor_label=v.created_by_label or "PhotonVox", actor_source="direct", action="phone_system.publish_failed",
                 tenant_id=ps.tenant_id, target_type="phone_system", target_id=ps.id, version=v.number, error=error[:300], restored=restored)
    db.commit()
    return "failed"


# A put-back that failed (the link dropped halfway, the engine refused) leaves the engine holding what nobody knows (December audit VOX-A-3): the
# worker tries it again after a minute, two, four... up to an hour, for a day. After that only a person does: an engine someone has since put
# right by hand is not written days later by itself.
NOT_PUT_BACK = "putting the previous version back failed too"
PUT_BACK_FIRST_S, PUT_BACK_MAX_S, PUT_BACK_FOR = 60, 3600, timedelta(days=1)


def retry_put_backs(db: Session, connect: Connect = connect, now: Optional[datetime] = None) -> int:
    """Put back what a failed publish could not (`phone_system.put_back`), for each phone system whose next try has come and that has no newer
    version waiting (its publish settles it). Returns how many were put back. Commits per phone system."""
    done = 0
    for pid in db.execute(select(PhoneSystem.id).where(PhoneSystem.put_back.is_not(None))).scalars().all():
        at = now or utcnow()
        ps = lock(db, db.get(PhoneSystem, pid))
        due = ps.put_back
        if due and db.execute(select(PhoneSystemVersion.id).where(PhoneSystemVersion.phone_system_id == pid, PhoneSystemVersion.state == "ready",
                                                                  PhoneSystemVersion.number > due["version"])).first():
            # A version after it is on the phones, published by a release that does not know this field (the way back, docs/DEPLOY.md): settled. Written again
            # here, that version would get this release's routes, minutes after somebody took them out.
            ps.put_back = None
            db.commit()
            continue
        if (not due or datetime.fromisoformat(due["next_at"]) > at or at - datetime.fromisoformat(due["since"]) > PUT_BACK_FOR
                or busy(db, ps) is not None):
            db.rollback()
            continue
        try:
            eng, agent = connect(db.get(PbxInstance, ps.instance_id))
            try:
                restored = _restore(db, ps, (eng, agent))
            finally:
                eng.dispose()
        except Exception as e:  # noqa: BLE001 - tried again after a longer wait
            db.rollback()
            tries = due["tries"] + 1
            wait = min(PUT_BACK_MAX_S, PUT_BACK_FIRST_S * 2 ** tries)
            ps.put_back = {**due, "tries": tries, "next_at": (at + timedelta(seconds=wait)).isoformat()}
            db.commit()
            log.warning("putting %s back failed again (try %d, the next in %d s): %s: %s", pid, tries, wait, type(e).__name__, e)
            continue
        ps.put_back = None
        v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id, PhoneSystemVersion.number == due["version"])).scalar_one()
        v.error = v.error.split(f"; {NOT_PUT_BACK}")[0] + f"; {restored}"
        _app_devices(db, ps, v, None)              # as after any put-back: extensions written again have new SIP passwords
        audit.record(db, actor_id=None, actor_label="PhotonVox", actor_source="direct", action="phone_system.put_back", tenant_id=ps.tenant_id,
                     target_type="phone_system", target_id=ps.id, version=v.number, restored=restored)
        db.commit()
        log.info("%s was put back after version %s failed: %s", pid, v.number, restored)
        done += 1
    return done


def _plain(e: Exception) -> str:
    """A failed publish in a sentence an integrator can act on, with nothing of the engine's internals."""
    text_ = str(e)
    if isinstance(e, ValueError) and "already answered by another phone system" in text_:
        return f"publish failed: a number is already in use on the engine by another organization ({settings.photon_told})"
    if isinstance(e, domains.AddError):
        return f"publish failed: the phone system's domain could not be added to the engine ({settings.photon_told})"
    return f"publish failed: the engine did not take the change ({settings.photon_told})"


def numbered(db: Session, ps: PhoneSystem, document: Mapping[str, Any]) -> Dict[str, Any]:
    """A raw document with every shared box numbered: the number the running version gives a box of the same key where the document says none
    (a draft saved before boxes carried a number, or by a page that leaves it out), else as `with_box_numbers` reads it. So a box added to
    a draft never renumbers one the engine already holds."""
    live = db.execute(select(PhoneSystemVersion.document).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                                PhoneSystemVersion.number == ps.published_version)).scalar_one_or_none() \
        if ps.published_version is not None else None
    return dict(with_box_numbers(keep_box_numbers(dict(document), live)))


def queue(db: Session, ps: PhoneSystem, document: Mapping[str, Any], who_id: Optional[uuid.UUID], who_label: str, note: str = "") -> PhoneSystemVersion:
    """A new version to publish (the API's side). Numbered after the last one. Its shared boxes carry their numbers (`numbered`)."""
    last = db.execute(select(PhoneSystemVersion.number).where(PhoneSystemVersion.phone_system_id == ps.id)
                      .order_by(PhoneSystemVersion.number.desc())).scalars().first() or 0
    v = PhoneSystemVersion(tenant_id=ps.tenant_id, phone_system_id=ps.id, number=last + 1, document=numbered(db, ps, document), note=note[:200],
                           created_by=who_id, created_by_label=who_label[:320])
    db.add(v)
    return v


INTERRUPTED_AFTER_S = 20 * 60      # a publish takes seconds to a few minutes; older than this, nobody is still publishing it
BUSY = ("queued", "publishing")


def busy(db: Session, ps: PhoneSystem) -> Optional[PhoneSystemVersion]:
    """A version of this phone system still waiting or being published (a new one waits for it: the API's and the operator's rule)."""
    return db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id, PhoneSystemVersion.state.in_(BUSY))
                      .order_by(PhoneSystemVersion.number)).scalars().first()


def recover_interrupted(db: Session, older_than_s: float = INTERRUPTED_AFTER_S, phone_system_id: Optional[uuid.UUID] = None) -> int:
    """Versions left "publishing" by a process that stopped mid-way (a deploy, a crash; audit VOX-A-3, VOX-B-6) are marked failed so the phone
    system can be published or undone again. The engine is not written here: it may hold that version whole (the write is one transaction)
    or not at all, and its cache may not have been cleared; the drift check that follows shows which, and the next publish or undo puts the
    phone system right. The worker runs this at start and every tick, for versions older than a publish can take."""
    cutoff = utcnow() - timedelta(seconds=older_than_s)
    q = select(PhoneSystemVersion).where(PhoneSystemVersion.state == "publishing", PhoneSystemVersion.created_at <= cutoff)
    if phone_system_id is not None:
        q = q.where(PhoneSystemVersion.phone_system_id == phone_system_id)
    found = db.execute(q).scalars().all()
    for v in found:
        log.warning("version %s of %s was left publishing: marked failed", v.number, v.phone_system_id)
        ps = db.get(PhoneSystem, v.phone_system_id)
        _fail(db, ps, v, "publish interrupted (PhotonVox stopped while publishing it); the engine may hold part of it: publish again or undo", None)
    return len(found)


PUBLISH_PASS_S = 20 * 60           # no new version is begun after this long: the rest waits for the worker's next pass, seconds later


def publish_queued(db: Session, connect: Connect = connect) -> int:
    """The worker's job: publish queued versions, oldest first (a phone system's versions in order). A long queue (every phone system published again
    after a release) goes in passes, so the job never nears the limit past which the worker ends itself (app/worker.py LIMIT_S), in the middle of one."""
    done, started = 0, time.monotonic()
    for vid in db.execute(select(PhoneSystemVersion.id).where(PhoneSystemVersion.state == "queued").order_by(PhoneSystemVersion.created_at)).scalars().all():
        if done and time.monotonic() - started > PUBLISH_PASS_S:
            break
        v = db.get(PhoneSystemVersion, vid)
        tenant = db.get(Tenant, v.tenant_id)
        if tenant is None or tenant.status != "active":
            # Queued before the directory suspended or removed the organization (audit VOX-A-2): not published, nothing on the engine touched.
            _fail(db, db.get(PhoneSystem, v.phone_system_id), v, "not published: the organization is suspended or no longer served", None)
        else:
            publish_version(db, vid, connect)
        done += 1
    return done


# ---- hand edits (drift) ----


# Rows a person may add by hand in FusionPBX's screens; any in the domain that PhotonVox did not write, and did not know of when it took the
# domain over, are listed (and left alone). Since 2026-12-12 (docs/ENGINE.md, "HUEPC under PhotonVox"): dial plans of the domain (a route or a
# feature added by hand runs before or beside PhotonVox's), a menu's options, a group's members and voicemail boxes too. A domain's FusionPBX
# standard dial plans (app/engine/defaults.py: known by FusionPBX's app uuids) are not hand-made.
HAND_MADE = {"v_extensions": "extension", "v_ring_groups": "ring_group_extension", "v_ivr_menus": "ivr_menu_name", "v_destinations": "destination_number",
             "v_dialplans": "dialplan_name", "v_ivr_menu_options": "ivr_menu_option_digits", "v_ring_group_destinations": "destination_number",
             "v_voicemails": "voicemail_id"}


@functools.lru_cache(maxsize=1)
def _standard_apps() -> List[str]:
    """FusionPBX's own app uuids of a domain's standard dial plans, from every reviewed contract (app/engine/defaults.py)."""
    return sorted({d["row"]["app_uuid"] for v in defaults.CONTRACTS for d in defaults.contract_for(v)["dialplans"]})


def _as_written(h: Mapping[str, Any], w: Mapping[str, Any], digest: str) -> bool:
    """Whether the engine's row `h` is still what the last publish wrote (`digest`, its fingerprint in the manifest). The build `w` made now lends the
    types a database read loses, column by column; a column that differs is tried as the builder would have written it."""
    def typed(v: Any) -> Any:
        if isinstance(v, Decimal) and v == int(v):
            return int(v)
        return v if v is None or isinstance(v, (bool, int, str)) else str(v)
    same = {c: v for c, v in w.items() if c in fusionpbx.AUDIT or isinstance(v, fusionpbx.Secret) or norm(h.get(c)) == norm(v)}
    other = {c: typed(h.get(c)) for c in w if c not in same}
    switches = {c: norm(v) for c, v in other.items()}               # (FusionPBX's text switches: "true" was written as a boolean)
    return digest in (fusionpbx.row_hash({**same, **other}), fusionpbx.row_hash({**same, **switches}))


def compare(conn: Any, b: fusionpbx.Build, domain_uuid: str, known: Collection[str] = (), domain_name: Optional[str] = None,
            written: Optional[Mapping[str, str]] = None) -> Dict[str, List[Dict[str, Any]]]:
    """What differs on the engine from a build: PhotonVox's columns of each row it wrote (changed, or the row missing), the switched-off features,
    the domain itself (its row missing, renamed or switched off, given its name), and rows added by hand (listed, never touched). `known`:
    "table:id" of rows that are not PhotonVox's but are not news either (a taken-over domain's hand-built rows, watched by their hashes).
    `written`: what the last publish wrote ("table:id" -> fingerprint, the manifest). A row that is still exactly that, or that it never wrote, was
    not changed by anybody: this PhotonVox builds it differently than the one that published it. Those are `waiting` for the next publish, never
    a hand edit (reviewed 2026-12-23: after a release every customer read that someone had changed their phone system by hand)."""
    waiting: List[Dict[str, Any]] = []
    changed: List[Dict[str, Any]] = []
    missing: List[Dict[str, Any]] = []
    extra: List[Dict[str, Any]] = []
    if domain_name is not None:
        row = conn.execute(text("select domain_name, domain_enabled from v_domains where domain_uuid = :d"), {"d": domain_uuid}).first()
        if row is None:
            missing.append({"table": "v_domains", "uuid": domain_uuid})
        elif row.domain_name != domain_name or str(row.domain_enabled).lower() not in ("true", "t", "1"):
            changed.append({"table": "v_domains", "uuid": domain_uuid, "columns": [c for c, bad in (("domain_name", row.domain_name != domain_name),
                            ("domain_enabled", str(row.domain_enabled).lower() not in ("true", "t", "1"))) if bad]})
    for table in fusionpbx.TABLES:
        want = {r[fusionpbx.KEYS[table]]: r for r in b.rows[table]}
        if not want:
            continue
        cols = sorted({c for r in want.values() for c in r if not isinstance(r[c], fusionpbx.Secret) and c not in fusionpbx.AUDIT})
        rows = conn.execute(text(f"select {', '.join(cols)} from {table} where {fusionpbx.KEYS[table]} = any(cast(:ids as uuid[])) "
                                 "and domain_uuid = :d"), {"ids": list(want), "d": domain_uuid}).mappings().all()
        have = {str(r[fusionpbx.KEYS[table]]): r for r in rows}
        for key, w in want.items():
            h = have.get(key)
            before = (written or {}).get(f"{table}:{key}")
            if h is None:
                (waiting if written is not None and before is None else missing).append({"table": table, "uuid": key})
                continue
            diff = [c for c in cols if c in w and not isinstance(w.get(c), fusionpbx.Secret) and norm(h[c]) != norm(w.get(c))]
            if diff:
                (waiting if before is not None and _as_written(h, w, before) else changed).append({"table": table, "uuid": key, "columns": diff})
    # FusionPBX's EXCLUDED dial plans (app/engine/defaults.py: listen-in, and the six left out until Connor decides) are not standard here
    # unless the document switches them (a domain added before they were left out): one in the domain otherwise was added by hand, or by
    # `upgrade.php --defaults`, and is listed.
    standard = [a for a in _standard_apps() if a not in defaults.EXCLUDED or a in b.features]
    for table, label in HAND_MADE.items():
        ours = [r[fusionpbx.KEYS[table]] for r in b.rows[table]] + [k.split(":", 1)[1] for k in known if k.startswith(table + ":")]
        also = " and (app_uuid is null or not (app_uuid = any(cast(:std as uuid[]))))" if table == "v_dialplans" else ""
        for r in conn.execute(text(f"select {fusionpbx.KEYS[table]} as id, {label} as label from {table} where domain_uuid = :d "
                                   f"and not ({fusionpbx.KEYS[table]} = any(cast(:ids as uuid[]))){also}"), {"d": domain_uuid, "ids": ours, "std": standard}):
            extra.append({"table": table, "uuid": str(r.id), "label": r.label})
    for app_uuid, enabled in b.features.items():
        for r in conn.execute(text("select dialplan_uuid, dialplan_name, dialplan_enabled from v_dialplans where domain_uuid = :d and app_uuid = :a"),
                              {"d": domain_uuid, "a": app_uuid}):
            if bool(r.dialplan_enabled) != enabled:
                changed.append({"table": "v_dialplans", "uuid": str(r.dialplan_uuid), "columns": ["dialplan_enabled"], "name": r.dialplan_name})
    return {"changed": changed, "missing": missing, "extra": extra, **({"waiting": waiting} if waiting else {})}


def watch_extras(conn: Any, extras: Mapping[str, str], domain_uuid: str) -> List[Dict[str, Any]]:
    """An adopted domain's hand-built rows (not PhotonVox's, never written): each one's columns now against its hash when adopted. A change or
    a removal is reported (a hand edit); PhotonVox does not put them back."""
    out: List[Dict[str, Any]] = []
    by: Dict[str, Dict[str, str]] = {}
    for k, h in extras.items():
        table, uid = k.split(":", 1)
        by.setdefault(table, {})[uid] = h
    for table, want in sorted(by.items()):
        key = fusionpbx.KEYS[table]
        cols = [r[0] for r in conn.execute(text("select column_name from information_schema.columns where table_schema = current_schema() and table_name = :t "
                                                "and has_column_privilege(current_user, quote_ident(table_schema) || '.' || table_name, column_name, 'select') "
                                                "order by ordinal_position"), {"t": table})]
        cols = [c for c in cols if c not in fusionpbx.AUDIT and c not in SECRET_COLUMNS]
        # A dial plan's details often carry no domain (FusionPBX's screens leave it empty): they are found by their own ids, which the adoption
        # took from the domain's dial plans.
        scope = "" if table == "v_dialplan_details" else " and domain_uuid = :d"
        rows = conn.execute(text(f"select {', '.join(cols)} from {table} where {key} = any(cast(:ids as uuid[])){scope}"),
                            {"ids": list(want), "d": domain_uuid}).mappings().all()
        have = {str(r[key]): extra_hash(dict(r)) for r in rows}
        for uid, h in want.items():
            if uid not in have:
                out.append({"table": table, "uuid": uid, "kind": "removed"})
            elif have[uid] != h:
                out.append({"table": table, "uuid": uid, "kind": "changed"})
    return out


@functools.lru_cache(maxsize=1)
def _contract_entries() -> Dict[str, Dict[str, Any]]:
    """FusionPBX app uuid -> its standard dial plan in the reviewed contracts (the newest version's where they differ)."""
    out: Dict[str, Dict[str, Any]] = {}
    for v in sorted(defaults.CONTRACTS):
        out.update({d["row"]["app_uuid"]: d for d in defaults.contract_for(v)["dialplans"]})
    return out


def standard_drift(conn: Any, domain_uuid: str, domain_name: str, managed: Collection[str] = ()) -> List[Dict[str, Any]]:
    """The domain's standard dial plans under PhotonVox's ids (written by add-domain or add-standard-features) against the reviewed
    contract, each with its details: a column or a detail changed by hand is listed (the PINs, made per dial plan, are not compared; nor is
    `dialplan_enabled` of a feature the document manages, `managed`, which the comparison above covers). These rows are in no build, so
    nothing else would see them: a call limit or call block switched on, or a caller ID default edited, ahead of the emergency route
    changes what a 911 call meets (docs/ENGINE.md). A dial plan removed is not listed (it takes no call)."""
    entries = _contract_entries()
    ids = {defaults.dialplan_uuid(domain_uuid, a): a for a in entries}
    dps = [dict(r) for r in conn.execute(text(f"select dialplan_uuid, {', '.join(defaults.DIALPLAN_COLUMNS)} from v_dialplans where "
                                              "domain_uuid = :d and dialplan_uuid = any(cast(:ids as uuid[]))"),
                                         {"d": domain_uuid, "ids": list(ids)}).mappings()]
    dets = [dict(r) for r in conn.execute(text(f"select dialplan_uuid, {', '.join(defaults.DETAIL_COLUMNS)} from v_dialplan_details where "
                                               "dialplan_uuid = any(cast(:ids as uuid[]))"), {"ids": [str(d["dialplan_uuid"]) for d in dps]}).mappings()]
    out: List[Dict[str, Any]] = []
    for d in sorted(dps, key=lambda d: str(d["dialplan_uuid"])):
        uid = str(d["dialplan_uuid"])
        app, want = ids[uid], entries[ids[uid]]
        (have,) = defaults.normalize([d], [x for x in dets if str(x["dialplan_uuid"]) == uid], domain_uuid, domain_name)
        cols = [c for c in defaults.DIALPLAN_COLUMNS if norm(have["row"][c]) != norm(want["row"][c]) and not (c == "dialplan_enabled" and app in managed)]
        if [{c: norm(v) for c, v in x.items()} for x in have["details"]] != [{c: norm(v) for c, v in x.items()} for x in want["details"]]:
            cols.append("details")
        if cols:
            out.append({"table": "v_dialplans", "uuid": uid, "name": want["row"]["dialplan_name"], "order": norm(d.get("dialplan_order")),
                        "columns": cols})
    return out


def engine_listen_in(conn: Any) -> List[Dict[str, Any]]:
    """The engine's enabled global dial plans (every domain's calls pass through them) that let a phone hear, join or take another's call
    (defaults.REACH_IN). Listed in every drift check, not a change of the phone system's state: they are the engine's (docs/DEPLOY.md has
    Connor's command to switch live-a's off, and `watch-outside` then holds them off)."""
    rows = conn.execute(text("select dialplan_uuid, dialplan_name, dialplan_order, dialplan_xml from v_dialplans where dialplan_enabled = true "
                             "and (domain_uuid is null or dialplan_context in ('global', '${domain_name}')) order by dialplan_order, dialplan_name")).mappings()
    return [{"table": "v_dialplans", "uuid": str(r["dialplan_uuid"]), "name": r["dialplan_name"], "order": norm(r["dialplan_order"])}
            for r in rows if defaults.REACH_IN.search(r["dialplan_xml"] or "")]


SECRET_COLUMNS = {"password", "voicemail_password", "ivr_menu_pin_number"}


def extra_hash(row: Mapping[str, Any]) -> str:
    """A hand-built row's fingerprint: every column but FusionPBX's bookkeeping and the secrets, normalized."""
    body = {k: stored_norm(v) for k, v in row.items() if k not in fusionpbx.AUDIT and k not in SECRET_COLUMNS}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def known_rows(adoption: Optional[Mapping[str, Any]]) -> List[str]:
    """A taken-over domain's rows that were there when PhotonVox adopted it ("table:id"): its objects' rows, its hand-built extras, the
    dial plans its protections retired and the hand-built ones it keeps. Not news in a drift check (the extras are watched by their hashes
    instead; the kept ones are compared as PhotonVox's own)."""
    a = adoption or {}
    return sorted(set(a.get("rows") or {}) | set(a.get("extras") or {}) | {f"v_dialplans:{u}" for u in a.get("retire") or []}
                  | set(a.get("kept") or {}))


# What a taken-over domain's calls depend on outside its own rows (`manage watch-outside`): every dial plan of no domain (FusionPBX's global
# and public ones, which every call passes through) with its details, and the domain's recordings (the greetings its menus name). table ->
# (key, which rows, columns left out besides the bookkeeping and the secrets).
_GLOBAL = "(domain_uuid is null or dialplan_context in ('global', '${domain_name}'))"     # FusionPBX runs these for every domain
OUTSIDE = {"v_dialplans": ("dialplan_uuid", _GLOBAL, ()),
           "v_dialplan_details": ("dialplan_detail_uuid", f"dialplan_uuid in (select dialplan_uuid from v_dialplans where {_GLOBAL})", ()),
           "v_recordings": ("recording_uuid", "domain_uuid = cast(:d as uuid)", ("recording_base64",))}


def outside_rows(conn: Any, domain_uuid: str) -> Dict[str, str]:
    """"table:id" -> hash (extra_hash: every readable column but the bookkeeping and the secrets) of the rows OUTSIDE names."""
    out: Dict[str, str] = {}
    for table, (key, where, skip) in OUTSIDE.items():
        cols = [r[0] for r in conn.execute(text("select column_name from information_schema.columns where table_schema = current_schema() and table_name = :t "
                                                "and has_column_privilege(current_user, quote_ident(table_schema) || '.' || table_name, column_name, 'select') "
                                                "order by ordinal_position"), {"t": table})]
        cols = [c for c in cols if c not in fusionpbx.AUDIT and c not in SECRET_COLUMNS and c not in skip]
        if key not in cols:
            continue                          # a table this login may not read (or the engine has not): not watched
        for r in conn.execute(text(f"select {', '.join(cols)} from {table} where {where}"), {"d": domain_uuid}).mappings():
            out[f"{table}:{r[key]}"] = extra_hash(dict(r))
    return out


def watch_outside(conn: Any, baseline: Mapping[str, str], domain_uuid: str) -> List[Dict[str, Any]]:
    """Those rows now against the baseline kept for a taken-over domain: changed, removed or added. A change there changes how the domain's
    calls go (a global dial plan, a menu's greeting), and no publish puts it back."""
    now = outside_rows(conn, domain_uuid)
    out = [{"table": k.split(":", 1)[0], "uuid": k.split(":", 1)[1], "kind": "removed" if k not in now else "changed"}
           for k in sorted(baseline) if now.get(k) != baseline[k]]
    return out + [{"table": k.split(":", 1)[0], "uuid": k.split(":", 1)[1], "kind": "added"} for k in sorted(set(now) - set(baseline))]


def check_drift(db: Session, ps: PhoneSystem, connect: Connect = connect) -> Dict[str, Any]:
    """Compare the engine with the running version and record it on the phone system; a change or a missing row marks it "changed" (and, for
    a taken-over domain, a hand-built row changed or removed, or a global dial plan or a recording changed since its baseline; and a standard
    dial plan under PhotonVox's ids that differs from the contract). The engine's global listen-in dial plans are listed, not a change; nor is what
    this PhotonVox would write differently than the one that published (`waiting`: the next publish brings it). A phone system whose last publish
    failed is compared too and stays "failed": what was found is in `drift`."""
    v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id, PhoneSystemVersion.number == ps.published_version)).scalar_one()
    instance = db.get(PbxInstance, ps.instance_id)
    plan = compile_plan(Document.model_validate(v.document), context(db, ps, instance, enforce_gate=False, running=v))
    b = fusionpbx.build(plan, target(ps, instance, get_speech() is not None))     # the running version as built, without put-backs (publish.with_managed): those belong to the next publish
    eng, _agent = connect(instance)
    try:
        with eng.connect() as conn:
            # (what is recorded as written is the running version's only when the last publish went through: one that was cut off after its write left its
            # own rows there, and those are not waiting, they are what is wrong)
            written = {f"{m['table']}:{m['uuid']}": m["hash"] for m in manifest(db, ps)} if ps.status in ("ready", "changed") else None
            found = compare(conn, b, str(ps.domain_uuid), known_rows(ps.adoption), ps.domain_name, written)
            if ps.adoption and ps.adoption.get("extras"):
                found["hand_built_changed"] = watch_extras(conn, ps.adoption["extras"], str(ps.domain_uuid))
            if ps.adoption and ps.adoption.get("outside"):
                found["outside_changed"] = watch_outside(conn, ps.adoption["outside"], str(ps.domain_uuid))
            found["standard_changed"] = standard_drift(conn, str(ps.domain_uuid), ps.domain_name, b.features)
            found["engine_listen_in"] = engine_listen_in(conn)
    finally:
        eng.dispose()
    result = {"checked_at": utcnow().isoformat(), "version": v.number, **found}
    ps.drift = result
    if ps.status in ("ready", "changed"):
        ps.status = "changed" if (found["changed"] or found["missing"] or found.get("hand_built_changed") or found.get("outside_changed")
                                  or found["standard_changed"]) else "ready"
    db.commit()
    return result


def check_all_drift(db: Session, connect: Connect = connect) -> int:
    """Check every running phone system, one whose last publish failed included (December audit VOX-A-3: hand edits there, 911's route among
    them, went unseen until the next good publish); returns how many were checked. One that fails (its engine down, a version that no longer compiles) is
    logged and skipped, never allowed to stop the checks of the phone systems after it. An engine whose database cannot be reached is tried
    once a round."""
    n = 0
    silent = set()
    for ps in db.execute(select(PhoneSystem).where(PhoneSystem.status.in_(("ready", "changed", "failed")),
                                                   PhoneSystem.published_version.is_not(None))).scalars().all():
        pid, engine_id = ps.id, ps.instance_id
        if engine_id in silent:
            continue
        try:
            check_drift(db, ps, connect)
            n += 1
        except Exception as e:  # noqa: BLE001 - one phone system's failure must not skip the others
            db.rollback()
            log.warning("drift check of %s failed: %s: %s", pid, type(e).__name__, e)
            if isinstance(e, OperationalError):
                silent.add(engine_id)
    return n
