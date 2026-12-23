"""Keeping each engine's vox-gateway current (docs/A1-PLAN.md D3, §8.4). Runs as the system (vox_system).

- **bump** marks a phone system due: `gateway_push.revision` passes `pushed_revision`. It is one upsert that takes the row's lock, so a push
  in flight either sees the change that bumped (it locked the row after it) or leaves the phone system due for the next (it held the lock).
  Only a phone system on an engine with a gateway, and not taken over in place (D11), is ever due.
- **push** sends one phone system's snapshot: the row locked, then everything read (the phone system and its instance again too) and built
  (registry.py), the revision `max(previous + 1, unix ms)` set and sealed, committed, then the PUT. A 200 records the revision and content
  hash it carried, only if newer; a 409 lifts the revision to the gateway's for the next try; any other failure is kept in a plain sentence
  (`gateway_push.error`), the details in the log.
- **push_due** pushes every due phone system (the worker, every tick, first), trying a gateway that did not answer only once a pass (its
  instance's other phone systems stay due); **push_now** is a route's immediate push after an enrollment or
  a sign-out, in a background task (the "refused within seconds" path); **mark_due** bumps from a route whose own session cannot (vox_app has
  no grant on gateway_push).
- **sweep** (the worker, every 300 s; `manage gateway-sweep`), for each instance with a gateway: reads `/v1/status` into
  `pbx_instance.gateway_status` (a signed request, which also resets the gateway's max-silence clock); writes `app_device.last_seen_at` from
  `/v1/devices/seen` when it moved 5 minutes or more, and signs out browser devices unseen for 30 days (`idle`); marks the phones it cannot
  wake by push (`/v1/devices/unwakeable`) and signs out those gone for 30 days (`_unwakeable`); rebuilds every phone system
  and bumps those whose content hash differs from what was pushed (a missed bump, an expired tombstone) or whose revision on the gateway is
  not the one pushed (a gateway that lost its disk); then pushes them. A gateway that answers for another instance is trusted for nothing.
- **delete_phone_system** drops a domain from its gateway (`set-gateway … off`, `demo remove`).

A gateway is reached through `Make`, `(admin URL, secret) -> client` (HttpGateway; tests pass a fake).
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import audit, crypto
from app.config import settings
from app.db import SystemSession
from app.document.model import PhoneSystem as Document
from app.engine.service import serves_apps
from app.gateway import registry
from app.gateway.client import Conflict, GatewayError, HttpGateway, Unreachable
from app.models import AppDevice, EngineSecret, GatewayPush, PbxInstance, PhoneSystem, PhoneSystemVersion, PhoneUserLink, Tenant, utcnow

log = logging.getLogger("photonvox.gateway")

Make = Callable[[str, str], Any]          # (admin URL, secret) -> a client with HttpGateway's methods
SEEN_STEP = timedelta(minutes=5)          # last_seen_at is written when it moved at least this much (§8.4)
IDLE = timedelta(days=30)                 # a browser device unseen this long is signed out (§8.4; Connor: confirm, §17 #14)
GONE_AFTER = timedelta(days=7)            # and a phone unseen that long only once it reads "Can't be woken" for this long: opening its app mends it


@dataclass
class Pushed:
    phone_system_id: str
    domain: str
    ok: bool
    revision: Optional[int] = None
    error: str = ""
    unreachable: bool = False             # the gateway did not answer, or its settings could not be used: so would the next push there


def client_for(instance: PbxInstance, make: Make = HttpGateway) -> Any:
    """The instance's gateway, signed with its sealed secret. GatewayError when its settings cannot be used (the sentence says so)."""
    try:
        return make(instance.gateway["admin_url"], crypto.unseal(instance.gateway_secret_sealed))
    except Exception as e:  # noqa: BLE001 - a bad stored URL or a secret sealed under a key no longer held
        log.warning("gateway of instance %s: its settings could not be used: %s", instance.name, type(e).__name__)
        raise GatewayError(f"the gateway's settings could not be used ({settings.photon_told})") from e


def _eligible(ps: Optional[PhoneSystem], instance: Optional[PbxInstance]) -> bool:
    """A phone system that has a registry: its engine has a gateway, and it was not taken over in place (D11: no app lines)."""
    return ps is not None and ps.adoption is None and instance is not None and serves_apps(instance)


# ---- due -------------------------------------------------------------------------------------------------------------------------------

def bump(s: Session, phone_system_id: uuid.UUID) -> bool:
    """Mark one phone system due, in the caller's transaction. False (nothing marked) when it has no registry."""
    ps = s.get(PhoneSystem, phone_system_id)
    instance = s.get(PbxInstance, ps.instance_id) if ps is not None else None
    if not _eligible(ps, instance):
        return False
    stmt = insert(GatewayPush).values(phone_system_id=ps.id, tenant_id=ps.tenant_id, instance_id=ps.instance_id, revision=1,
                                      pushed_revision=0, pushed_hash="", error="")
    s.execute(stmt.on_conflict_do_update(index_elements=["phone_system_id"], set_={
        "revision": func.greatest(GatewayPush.revision, GatewayPush.pushed_revision) + 1,
        "tenant_id": stmt.excluded.tenant_id, "instance_id": stmt.excluded.instance_id}))
    return True


def bump_all(s: Session, phone_system_ids: Iterable[uuid.UUID]) -> int:
    return sum(1 for ps_id in sorted(set(phone_system_ids), key=str) if bump(s, ps_id))


def bump_organization(s: Session, tenant_id: uuid.UUID) -> int:
    return bump_all(s, s.execute(select(PhoneSystem.id).where(PhoneSystem.tenant_id == tenant_id)).scalars())


def bump_instance(s: Session, instance_id: uuid.UUID) -> int:
    return bump_all(s, s.execute(select(PhoneSystem.id).where(PhoneSystem.instance_id == instance_id)).scalars())


def mark_due(phone_system_id: uuid.UUID) -> None:
    """Bump in a system session of its own (a route whose session is vox_app's, after it committed). Never raises: the sweep catches a
    phone system this misses within five minutes."""
    with SystemSession() as s:
        try:
            bump(s, phone_system_id)
            s.commit()
        except Exception:  # noqa: BLE001
            log.exception("could not mark phone system %s due for its gateway", phone_system_id)
            s.rollback()


# ---- the snapshot ------------------------------------------------------------------------------------------------------------------------

def published_users(s: Session, ps: PhoneSystem) -> Dict[str, Any]:
    """The published version's users (none before the first publish)."""
    if ps.published_version is None:
        return {}
    raw = s.execute(select(PhoneSystemVersion.document).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                              PhoneSystemVersion.number == ps.published_version)).scalar_one()
    return dict(Document.model_validate(raw).users)


def _push_token(d: AppDevice) -> Optional[str]:
    """The device's FCM token, unsealed for the snapshot (and nowhere else); None when it has none or the sealed value no longer opens (a key
    rotated out of SECRETS_KEY): the snapshot then lists the device as waking nothing. Never logged."""
    if d.wake != "fcm" or d.revoked_at is not None or not d.push_token_sealed:
        return None
    try:
        return crypto.unseal(d.push_token_sealed)
    except Exception:  # noqa: BLE001 - InvalidToken; what failed is the sealed value, which is never named
        log.warning("the push token of device %s could not be opened: it is sent as waking nothing", d.id)
        return None


def snapshot(s: Session, ps: PhoneSystem, instance: PbxInstance, key: str, now: datetime) -> Tuple[Dict[str, Any], str]:
    """registry.build over what the database holds now. SIP passwords are unsealed only inside the build, for lines a device uses (D5)."""
    tenant = s.get(Tenant, ps.tenant_id, populate_existing=True)
    head = registry.Head(instance_id=str(instance.id), phone_system_id=str(ps.id), tenant_id=str(ps.tenant_id), domain=ps.domain_name,
                         status="active" if tenant is not None and tenant.status == "active" else "suspended")
    rows = s.execute(select(AppDevice).where(AppDevice.phone_system_id == ps.id, or_(
        AppDevice.revoked_at.is_(None), AppDevice.revoked_at > now - timedelta(days=registry.TOMBSTONE_DAYS)))
                     .execution_options(populate_existing=True)).scalars()
    devices = [registry.Device(d.id, d.user_key, d.person_id, d.platform, d.public_key, d.wake, d.revoked_at, _push_token(d)) for d in rows]
    links = {x.user_key: x.person_id for x in s.execute(select(PhoneUserLink).where(PhoneUserLink.phone_system_id == ps.id)
                                                         .execution_options(populate_existing=True)).scalars()}

    def secret_for(label: str) -> Optional[str]:
        row = s.get(EngineSecret, (ps.id, label))
        return crypto.unseal(row.sealed) if row is not None else None
    return registry.build(head, published_users(s, ps), devices, links, secret_for, key, now)


def _row(s: Session, ps: PhoneSystem) -> GatewayPush:
    """The phone system's gateway_push row, made if missing, locked until the transaction ends (pushes and bumps serialize on it)."""
    s.execute(insert(GatewayPush).values(phone_system_id=ps.id, tenant_id=ps.tenant_id, instance_id=ps.instance_id, revision=0,
                                         pushed_revision=0, pushed_hash="", error="").on_conflict_do_nothing(index_elements=["phone_system_id"]))
    return s.execute(select(GatewayPush).where(GatewayPush.phone_system_id == ps.id).with_for_update().execution_options(populate_existing=True)).scalar_one()


def _failed(s: Session, ps: PhoneSystem, sentence: str, now: datetime, **values: Any) -> None:
    s.execute(update(GatewayPush).where(GatewayPush.phone_system_id == ps.id).values(error=sentence[:300], error_at=now, **values))
    s.commit()


# ---- pushing -----------------------------------------------------------------------------------------------------------------------------

def push(s: Session, phone_system_id: uuid.UUID, make: Make = HttpGateway, now: Optional[datetime] = None) -> Pushed:
    """One phone system's snapshot to its gateway (the steps in this module's docstring). Commits; never raises for the gateway's sake."""
    now = now or utcnow()
    # Sessions keep what they loaded across commits (expire_on_commit=False): a push reads everything afresh, so a sign-out committed after
    # the caller loaded its rows is in it.
    s.expire_all()
    ps = s.get(PhoneSystem, phone_system_id)
    instance = s.get(PbxInstance, ps.instance_id) if ps is not None else None
    if not _eligible(ps, instance):
        return Pushed(str(phone_system_id), ps.domain_name if ps is not None else "", False, error="it has no gateway registry")
    if not registry.DOMAIN.fullmatch(ps.domain_name):
        _row(s, ps)
        _failed(s, ps, "its domain is not in the gateway contract's form", now)
        return Pushed(str(ps.id), ps.domain_name, False, error="its domain is not in the gateway contract's form")
    row = _row(s, ps)
    # Everything is read again once the row is locked: a publish (its bump takes this lock) or `set-gateway … off` that committed while this
    # waited is in this push, not behind it (the published version's users, the gateway's settings and secret).
    s.refresh(ps)
    s.refresh(instance)
    if not _eligible(ps, instance):
        s.rollback()
        return Pushed(str(ps.id), ps.domain_name, False, error="it has no gateway registry")
    try:
        client = client_for(instance, make)
        key = crypto.unseal(instance.gateway_secret_sealed)
    except GatewayError as e:
        _failed(s, ps, str(e), now)
        return Pushed(str(ps.id), ps.domain_name, False, error=str(e), unreachable=True)
    body, content_hash = snapshot(s, ps, instance, key, now)
    revision = registry.next_revision(row.revision, now)
    row.revision, row.tenant_id, row.instance_id = revision, ps.tenant_id, ps.instance_id
    envelope = registry.seal(key, str(instance.id), ps.domain_name, revision, registry.plaintext(registry.stamp(body, revision, now)))
    s.commit()
    try:
        client.put_registry(ps.domain_name, envelope)
    except Conflict as e:
        log.info("gateway of %s holds revision %s for %s; the next push goes above it", instance.name, e.current, ps.domain_name)
        _failed(s, ps, str(e), now, revision=func.greatest(GatewayPush.revision, e.current))
        return Pushed(str(ps.id), ps.domain_name, False, revision, str(e))
    except GatewayError as e:
        log.warning("push of %s (%s) to the gateway of %s failed: %s", ps.id, ps.domain_name, instance.name, e)
        _failed(s, ps, str(e), now)
        return Pushed(str(ps.id), ps.domain_name, False, revision, str(e), unreachable=isinstance(e, Unreachable))
    s.execute(update(GatewayPush).where(GatewayPush.phone_system_id == ps.id, GatewayPush.pushed_revision < revision)
              .values(pushed_revision=revision, pushed_hash=content_hash, pushed_at=now, error="", error_at=None))
    s.commit()
    log.info("pushed %s (%s) revision %s to the gateway of %s", ps.id, ps.domain_name, revision, instance.name)
    return Pushed(str(ps.id), ps.domain_name, True, revision)


def push_due(s: Session, make: Make = HttpGateway, now: Optional[datetime] = None, instance_id: Optional[uuid.UUID] = None) -> int:
    """Push every due phone system (on one instance, if given). Returns how many were tried. One that fails in a way a push does not record
    (a stored document that no longer loads, say) is logged and left due; the others still go. A gateway that did not answer (or whose
    settings cannot be used) is tried once a pass: its instance's other phone systems stay due for the next pass, so one hung or unreachable
    gateway costs a tick one timeout, not one per phone system, and never holds up the other instances or the publishing after it."""
    due = s.execute(select(GatewayPush.phone_system_id).where(GatewayPush.revision > GatewayPush.pushed_revision)
                    .order_by(GatewayPush.phone_system_id)).scalars().all()
    tried = 0
    silent: Dict[uuid.UUID, int] = {}         # instance -> phone systems left due behind a gateway that did not answer this pass
    for ps_id in due:
        ps = s.get(PhoneSystem, ps_id)
        if ps is None or (instance_id is not None and ps.instance_id != instance_id) or not _eligible(ps, s.get(PbxInstance, ps.instance_id)):
            continue
        if ps.instance_id in silent:
            silent[ps.instance_id] += 1
            continue
        try:
            if push(s, ps_id, make, now).unreachable:
                silent[ps.instance_id] = 0
        except Exception:  # noqa: BLE001
            log.exception("push of phone system %s failed before it reached the gateway", ps_id)
            s.rollback()
        tried += 1
    for iid, left in silent.items():
        if left:
            log.warning("the gateway of instance %s did not answer: %d more phone system(s) left due for the next pass", iid, left)
    return tried


def push_now(phone_system_id: uuid.UUID, make: Make = HttpGateway) -> None:
    """A route's immediate push, run after its answer (FastAPI BackgroundTasks). Never raises: what it misses stays due for the worker."""
    with SystemSession() as s:
        try:
            push(s, phone_system_id, make)
        except Exception:  # noqa: BLE001
            log.exception("immediate push of phone system %s failed", phone_system_id)
            s.rollback()


def delete_phone_system(s: Session, ps: PhoneSystem, instance: PbxInstance, client: Any, now: Optional[datetime] = None) -> Optional[str]:
    """DELETE the phone system's domain from the gateway, at a revision above any it held (a 409 is tried once more, above the gateway's).
    None when it is gone, else the failure in a sentence. The gateway keeps the revision; so does gateway_push, with an empty hash (the
    gateway holds nothing of it)."""
    now = now or utcnow()
    revision = _delete_at(s, ps, now)
    try:
        try:
            client.delete_registry(ps.domain_name, str(instance.id), revision)
        except Conflict as e:
            revision = _delete_at(s, ps, now, e.current)
            client.delete_registry(ps.domain_name, str(instance.id), revision)
    except GatewayError as e:
        log.warning("DELETE of %s from the gateway of %s failed: %s", ps.domain_name, instance.name, e)
        _failed(s, ps, str(e), now)
        return str(e)
    s.execute(update(GatewayPush).where(GatewayPush.phone_system_id == ps.id)
              .values(pushed_revision=revision, pushed_hash="", pushed_at=now, error="", error_at=None))
    s.commit()
    return None


def _delete_at(s: Session, ps: PhoneSystem, now: datetime, above: int = 0) -> int:
    """The next revision (above `above` too), kept before the DELETE is sent, as a push keeps its revision before its PUT."""
    row = _row(s, ps)
    row.revision = registry.next_revision(max(row.revision, above), now)
    s.commit()
    return row.revision


# ---- revocation (shared with hooks.py and the sweep) -----------------------------------------------------------------------------------------

def revoke(s: Session, rows: Iterable[AppDevice], reason: str, label: str, source: str, now: Optional[datetime] = None) -> Set[uuid.UUID]:
    """Sign these devices out, each audited (`device.revoked`). Returns their phone systems (to bump)."""
    now = now or utcnow()
    touched: Set[uuid.UUID] = set()
    for d in rows:
        d.revoked_at, d.revoked_reason, d.revoked_by_label = now, reason, label[:120]
        d.wake, d.push_token_sealed, d.push_token_sha256, d.unwakeable_at = "none", "", "", None      # a signed-out device keeps no push token
        audit.record(s, actor_id=None, actor_label=label, actor_source=source, action="device.revoked", tenant_id=d.tenant_id,
                     target_type="app_device", target_id=d.id, user_key=d.user_key, reason=reason)
        touched.add(d.phone_system_id)
    return touched


# ---- the sweep ---------------------------------------------------------------------------------------------------------------------------

def _when(text_: str) -> Optional[datetime]:
    try:
        t = datetime.fromisoformat(text_.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo is not None else None


def _status(s: Session, instance: PbxInstance, now: datetime, status: Optional[Dict[str, Any]] = None, error: str = "") -> None:
    kept = {"read_at": registry.iso_ms(now), "status": status if status is not None else (instance.gateway_status or {}).get("status")}
    instance.gateway_status = {**kept, "error": error} if error else kept
    s.commit()


def _seen(s: Session, instance: PbxInstance, phone_systems: List[PhoneSystem], seen: Dict[str, str], now: datetime) -> Dict[str, int]:
    """last_seen_at from the gateway, for this instance's devices only; then browser devices unseen 30 days signed out."""
    devices = s.execute(select(AppDevice).where(AppDevice.phone_system_id.in_([p.id for p in phone_systems]))
                        .execution_options(populate_existing=True)).scalars().all()
    known = {str(d.id): d for d in devices}
    updated = unknown = 0
    for device_id, at in seen.items():
        d, t = known.get(device_id), _when(at)
        if d is None or t is None:
            unknown += 1
            continue
        t = min(t, now)
        if d.last_seen_at is None or t - d.last_seen_at >= SEEN_STEP:
            d.last_seen_at = t
            updated += 1
    if unknown:
        log.warning("the gateway of %s reports %d device(s) vox-api does not hold there", instance.name, unknown)
    idle = [d for d in devices if d.revoked_at is None and d.platform == "browser" and max(d.last_seen_at or d.created_at, d.created_at) < now - IDLE]
    bump_all(s, revoke(s, idle, "idle", "system", "system", now))
    s.commit()
    return {"seen_updated": updated, "unknown_devices": unknown, "idle_signed_out": len(idle)}


def _unwakeable(s: Session, phone_systems: List[PhoneSystem], ids: List[str], pushes: bool, now: datetime) -> Dict[str, int]:
    """Which phones the gateway cannot wake by push, and since when: they ring only while their app is open, and their owner and admins read so. A phone
    that registered a new address a moment ago is left for the next sweep (the list may be from before it). And the phones that are gone: the push
    service has not known them for GONE_AFTER and nothing was seen of them for IDLE, neither a connection nor a report. They are signed out, so they
    stop counting against their line's devices. The gateway hears that an address is dead only from a call to that phone, so a phone that merely sits
    in a drawer is told first and signed out a week later: until then opening its app gives it a new address. Never when the gateway itself has no
    push credential (`pushes`: its status says so): then it can wake no phone, and none is known to be gone."""
    dead = set(ids)
    woken = [d for d in s.execute(select(AppDevice).where(AppDevice.phone_system_id.in_([p.id for p in phone_systems]), AppDevice.revoked_at.is_(None),
                                                          AppDevice.wake != "none").execution_options(populate_existing=True)).scalars()]
    for d in woken:
        if str(d.id) not in dead:
            d.unwakeable_at = None
        elif d.unwakeable_at is None and (d.push_updated_at is None or d.push_updated_at < now - SEEN_STEP):
            d.unwakeable_at = now
    cannot = [d for d in woken if d.unwakeable_at is not None]
    gone = [d for d in cannot if pushes and d.unwakeable_at <= now - GONE_AFTER
            and max(d.last_seen_at or d.created_at, d.created_at, d.push_updated_at or d.created_at) < now - IDLE]
    bump_all(s, revoke(s, gone, "idle", "system", "system", now))
    s.commit()
    return {"unwakeable": len(cannot) - len(gone), "gone_signed_out": len(gone)}


def sweep_instance(s: Session, instance: PbxInstance, make: Make = HttpGateway, now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or utcnow()
    out: Dict[str, Any] = {"instance": instance.name}
    try:
        client = client_for(instance, make)
        key = crypto.unseal(instance.gateway_secret_sealed)
        status = client.status()
    except GatewayError as e:
        _status(s, instance, now, error=str(e))
        return {**out, "error": str(e)}
    if status.get("instance_id") != str(instance.id):
        log.error("the gateway at %s answers for instance %s, not %s: nothing it says is used", instance.gateway.get("admin_url"),
                  status.get("instance_id"), instance.id)
        _status(s, instance, now, error="the gateway answers for another instance")
        return {**out, "error": "the gateway answers for another instance"}
    _status(s, instance, now, status)
    phone_systems = [p for p in s.execute(select(PhoneSystem).where(PhoneSystem.instance_id == instance.id).order_by(PhoneSystem.domain_name))
                     .scalars().all() if p.adoption is None and registry.DOMAIN.fullmatch(p.domain_name)]
    try:
        out.update(_seen(s, instance, phone_systems, client.seen(), now))
    except GatewayError as e:
        out["seen_error"] = str(e)
    else:                               # only on what was just seen: a phone is not taken for gone on an old answer
        try:
            ids = client.unwakeable()
            if ids is not None:         # (an older gateway cannot say)
                push = status.get("push")
                out.update(_unwakeable(s, phone_systems, ids, isinstance(push, dict) and push.get("enabled") is True, now))
        except GatewayError as e:
            out["unwakeable_error"] = str(e)
    try:
        held: Optional[Dict[str, int]] = client.revisions()
    except GatewayError as e:
        held, out["revisions_error"] = None, str(e)
    due = 0
    for ps in phone_systems:
        row = s.get(GatewayPush, ps.id)
        _body, content_hash = snapshot(s, ps, instance, key, now)
        stale = row is None or row.pushed_hash != content_hash
        if held is not None:
            on_gateway = held.get(ps.domain_name)
            stale = stale or on_gateway != ((row.pushed_revision if row is not None else 0) or None)
            if row is not None and on_gateway is not None and on_gateway > row.revision:
                row.revision = on_gateway            # the next push goes above what the gateway holds
        if stale and bump(s, ps.id):
            due += 1
    if held is not None:
        others = set(held) - {p.domain_name for p in phone_systems}
        if others:
            log.warning("the gateway of %s holds %d domain(s) vox-api does not place there", instance.name, len(others))
        out["unknown_domains"] = len(others)
    s.commit()
    out["due"], out["pushed"] = due, push_due(s, make, now, instance.id)
    return out


def sweep(s: Session, make: Make = HttpGateway, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """The sweep over every instance with a gateway (this module's docstring)."""
    instances = [i for i in s.execute(select(PbxInstance).order_by(PbxInstance.name)).scalars().all() if serves_apps(i)]
    out = []
    for i in instances:
        name = i.name
        try:
            out.append(sweep_instance(s, i, make, now))
        except Exception:  # noqa: BLE001 - one instance's trouble never stops the others' sweep
            log.exception("the gateway sweep of %s failed", name)
            s.rollback()
            out.append({"instance": name, "error": "the sweep failed (the worker's log says why)"})
    return out


def on_gateway(s: Session, instance: PbxInstance) -> List[Dict[str, Any]]:
    """What vox-api last sent each phone system on the instance (for `manage gateway-status`; never a secret)."""
    rows = s.execute(select(PhoneSystem, GatewayPush).outerjoin(GatewayPush, GatewayPush.phone_system_id == PhoneSystem.id)
                     .where(PhoneSystem.instance_id == instance.id).order_by(PhoneSystem.domain_name)).all()
    return [{"domain": ps.domain_name, "organization": str(ps.tenant_id), "revision": g.revision if g else 0,
             "pushed_revision": g.pushed_revision if g else 0, "pushed_at": registry.iso_ms(g.pushed_at) if g and g.pushed_at else None,
             "due": bool(g and g.revision > g.pushed_revision), "error": g.error if g else ""} for ps, g in rows]

