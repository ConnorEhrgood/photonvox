"""Adding and removing a phone in GDMS, step by step, and keeping its status (ARCHITECTURE §12, §13; docs/GDMS.md). Runs as the system (the
worker, or the API's background task straight after the request).

Adding, in order, each step recorded when done so a retry continues where it stopped (idempotent by MAC):
  published  a new user's extension is on the engine (the version the request queued is ready)
  site       GDMS sites for the organization and the site exist (decision 11: under Photon's root site, organization, then site)
  server     the phone system's SIP server exists in GDMS (server = its SIP domain; the engine's outbound proxy and transport)
  account    the user's SIP account exists in GDMS with the extension's current password (from engine_secret; never logged or returned)
  device     the phone is in GDMS (MAC, serial, the site's GDMS site); a MAC GDMS already holds in Photon's organization counts as done
  line       the account is on line 1
Then the phone is ready, and the status job shows it come online in GDMS and register on the engine.

Removing: the device is deleted in GDMS (already gone counts as done) and the phone is recorded removed. **Deferred (demo slice): rotating the
extension's SIP password on removal** (decision 13) needs the engine writer to replace an existing secret; until then a removed phone keeps a
working password in its own memory until it is factory reset. docs/GDMS.md §8.
"""
from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, Iterable, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, crypto
from app.document.model import PhoneSystem as Document
from app.engine import service
from app.gdms import credentials, errors
from app.gdms.client import Credentials, GdmsClient
from app.gdms.errors import GdmsError
from app.models import (EngineSecret, Enrollment, GdmsConnection, GdmsSipAccount, GdmsSipServer, GdmsSite, PbxInstance, Phone, PhoneSystem,
                        PhoneSystemVersion, Site, Tenant, utcnow)

log = logging.getLogger("photonvox.phones")
ClientFactory = Callable[[Credentials], GdmsClient]
MAX_ATTEMPTS = 8
WAIT_S = 10                 # how soon a step waiting for a publish looks again
TRANSPORTS = {"udp": 0, "tcp": 1, "tls": 2}
STATUS = {1: "online", 0: "offline", -1: "abnormal"}
ACCOUNT_STATUS = {1: "normal", 0: "none", -1: "abnormal"}
FRESH_S, SETTLED_S = 20, 300        # a phone not yet registered is looked at every 20 s for its first hour, then every 5 minutes


def default_client(creds: Credentials) -> GdmsClient:
    return GdmsClient(creds)


class Waiting(Exception):
    """A step cannot run yet (a publish is still under way); looked at again shortly, not counted as an attempt."""


class StepFailed(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def secret_hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


# ---- the steps ----

def _published(db: Session, e: Enrollment, ps: PhoneSystem) -> None:
    if e.wait_version is None:
        return
    v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                    PhoneSystemVersion.number == e.wait_version)).scalar_one()
    if v.state in ("ready", "superseded"):
        return
    if v.state == "failed":
        raise StepFailed("publish_failed", f"The new user's extension could not be published: {v.error or 'the publish failed'}.")
    raise Waiting()


def _find_site(tree: Iterable[Dict[str, Any]], name: str, parent: Optional[int], under: Optional[int] = None) -> Optional[int]:
    """A site called `name` whose parent is `parent` (None: a top-level site), anywhere in GDMS's tree."""
    for node in tree:
        if node.get("siteName") == name and under == parent:
            return int(node["id"])
        found = _find_site(node.get("children") or [], name, parent, int(node["id"]))
        if found is not None:
            return found
    return None


def _node(db: Session, client: GdmsClient, conn: GdmsConnection, tenant_id: uuid.UUID, site_id: Optional[uuid.UUID], name: str,
          parent: Optional[int]) -> int:
    q = select(GdmsSite).where(GdmsSite.connection_id == conn.id, GdmsSite.tenant_id == tenant_id)
    q = q.where(GdmsSite.site_id == site_id) if site_id else q.where(GdmsSite.site_id.is_(None))
    row = db.execute(q).scalar_one_or_none()
    if row is not None:
        return row.gdms_site_id
    try:
        gid = client.site_add(name, parent, "PhotonVox")
    except GdmsError as err:
        if err.code != 20008:               # "site same deep has exist name": made before, its record lost
            raise
        gid = _find_site(client.site_list(), name[:64], parent)
        if gid is None:
            raise StepFailed("gdms_site", "GDMS has a site of that name that PhotonVox cannot find (Photon has been told).")
    db.add(GdmsSite(tenant_id=tenant_id, connection_id=conn.id, site_id=site_id, gdms_site_id=gid, name=name[:80]))
    db.commit()      # recorded at once: a later failure must not forget what GDMS now holds
    return gid


def _server(db: Session, client: GdmsClient, conn: GdmsConnection, ps: PhoneSystem, instance: PbxInstance) -> int:
    row = db.get(GdmsSipServer, (ps.id, conn.id))
    if row is not None:
        return row.gdms_server_id
    found = next((s for s in client.sip_server_list() if s.get("sipServer") == ps.domain_name), None)
    if found is not None:
        sid = int(found["id"])
    else:
        access = instance.sip_access or {}
        sid = client.sip_server_add(ps.domain_name, ps.domain_name, access.get("outbound_proxy"),
                                    TRANSPORTS.get(str(access.get("transport", "udp")).lower(), 0))
    db.add(GdmsSipServer(phone_system_id=ps.id, connection_id=conn.id, tenant_id=ps.tenant_id, gdms_server_id=sid, server=ps.domain_name))
    db.commit()      # recorded at once: a later failure must not forget what GDMS now holds
    return sid


def sip_password(db: Session, ps: PhoneSystem, extension: str) -> str:
    """The extension's SIP password as PhotonVox's adapter gave it (engine_secret, sealed). A phone system taken over in place has none."""
    row = db.get(EngineSecret, (ps.id, f"extension:{extension}"))
    if row is None:
        raise StepFailed("no_credential", "PhotonVox does not hold this extension's SIP password, so it cannot set up a phone for it "
                         "(Photon has been told).")
    return crypto.unseal(row.sealed)


def _account(db: Session, client: GdmsClient, conn: GdmsConnection, ps: PhoneSystem, server_id: int, extension: str, name: str) -> int:
    password = sip_password(db, ps, extension)
    want = secret_hash(password)
    row = db.get(GdmsSipAccount, (ps.id, extension, conn.id))
    if row is not None and row.secret_hash == want and row.display_name == name:
        return row.gdms_account_id
    if row is not None:
        client.sip_account_edit(row.gdms_account_id, server_id, extension, password, name)
        aid = row.gdms_account_id
    else:
        try:
            aid = client.sip_account_add(server_id, extension, password, name)
        except GdmsError as err:
            if err.code != 31004:           # "the same SIP account already exists under this server": made before, its record lost
                raise
            found = next((a for a in client.sip_account_list() if a.get("sipUserId") == extension and a.get("sipServer") == ps.domain_name), None)
            if found is None:
                raise StepFailed("gdms_account", "GDMS has this extension's account but PhotonVox cannot find it (Photon has been told).")
            aid = int(found["id"])
            client.sip_account_edit(aid, server_id, extension, password, name)
        row = GdmsSipAccount(phone_system_id=ps.id, extension=extension, connection_id=conn.id, tenant_id=ps.tenant_id, gdms_account_id=aid)
        db.add(row)
    row.secret_hash, row.display_name = want, name[:100]
    db.commit()      # recorded at once: a later failure must not forget what GDMS now holds
    return aid


def _device(client: GdmsClient, phone: Phone, site_gid: int, label: str) -> None:
    try:
        client.device_add(phone.mac, phone.serial, site_gid, label)
    except GdmsError as err:
        if err.code == 30007 and any(_bare(d.get("mac", "")) == phone.mac for d in client.device_list(phone.mac)):
            return                          # already in Photon's organization: added by an earlier try
        if err.transient:
            raise
        raise StepFailed(f"gdms_{err.code}", errors.plain(err.code))


def _line(client: GdmsClient, phone: Phone, account_id: int) -> None:
    try:
        client.assign_line(phone.mac, account_id, 1)
    except GdmsError as err:
        if err.code == 31018:               # "this account cannot be assigned to the same device repeatedly": already on it
            return
        if err.transient:
            raise
        raise StepFailed(f"gdms_{err.code}", errors.plain(err.code))


def _bare(mac: str) -> str:
    return mac.replace(":", "").replace("-", "").upper()


def _user(db: Session, ps: PhoneSystem, phone: Phone) -> Optional[Any]:
    if phone.user_key is None:
        return None
    v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                    PhoneSystemVersion.number == ps.published_version)).scalar_one_or_none()
    user = Document.model_validate(v.document).users.get(phone.user_key) if v else None
    if user is None:
        raise StepFailed("no_user", "The user is no longer in the published phone system.")
    return user


def _add(db: Session, e: Enrollment, phone: Phone, conn: GdmsConnection, client: GdmsClient) -> None:
    ps = db.get(PhoneSystem, phone.phone_system_id)
    done: List[str] = list(e.steps or [])

    def mark(step: str) -> None:
        if step not in done:
            done.append(step)
            e.steps = list(done)
            db.commit()      # recorded at once: a later failure must not forget what GDMS now holds

    _published(db, e, ps)
    mark("published")
    user = _user(db, ps, phone)
    tenant, site = db.get(Tenant, ps.tenant_id), db.get(Site, phone.site_id)
    org_gid = _node(db, client, conn, ps.tenant_id, None, tenant.name, conn.root_site_id)
    site_gid = _node(db, client, conn, ps.tenant_id, phone.site_id, site.name, org_gid)
    mark("site")
    account_id: Optional[int] = None
    if user is not None:
        server_id = _server(db, client, conn, ps, db.get(PbxInstance, ps.instance_id))
        mark("server")
        account_id = _account(db, client, conn, ps, server_id, user.extension, user.name)
        phone.extension = user.extension
        mark("account")
    _device(client, phone, site_gid, f"{user.extension} {user.name}" if user is not None else f"Unassigned {phone.mac[-6:]}")
    mark("device")
    if account_id is not None:
        _line(client, phone, account_id)
        mark("line")
    phone.state, phone.error_code, phone.error, phone.status_due_at = "ready", "", "", utcnow()
    e.state = "done"
    audit.record(db, actor_id=phone.created_by, actor_label=phone.created_by_label or "PhotonVox", actor_source="direct", action="phone.enrolled",
                 tenant_id=phone.tenant_id, target_type="phone", target_id=phone.id, mac=phone.mac, site=phone.site_id, user=phone.user_key)


def _remove(db: Session, e: Enrollment, phone: Phone, client: GdmsClient) -> None:
    code = client.device_delete(phone.mac)
    if code not in (None, 30000, 30014, 50025):     # deleted; or GDMS has no such device (already gone)
        raise StepFailed(f"gdms_{code}", errors.plain(code))
    e.steps, e.state = ["device_deleted"], "done"
    phone.state, phone.removed_at, phone.error_code, phone.error = "removed", utcnow(), "", ""
    audit.record(db, actor_id=phone.created_by, actor_label="PhotonVox", actor_source="direct", action="phone.removed_in_gdms",
                 tenant_id=phone.tenant_id, target_type="phone", target_id=phone.id, mac=phone.mac)


# ---- running them ----

def _fail(phone: Phone, e: Enrollment, code: str, message: str) -> None:
    e.state, e.error_code, e.error = "failed", code[:40], message
    phone.error_code, phone.error = code[:40], message
    phone.state = "failed" if e.kind == "add" else "ready"


def run_one(db: Session, enrollment_id: uuid.UUID, client_factory: ClientFactory = default_client) -> str:
    """One enrollment's steps, as far as they go now. Returns its state. Commits."""
    e = db.get(Enrollment, enrollment_id)
    if e is None or e.state != "queued":
        return e.state if e else "missing"
    phone = db.get(Phone, e.phone_id)
    now = utcnow()
    if phone.adopted:       # the routes never queue one: a second line, since nothing may be pushed to an adopted phone, and the phone is untouched
        e.state, e.error_code, e.error = "failed", "adopted", "This phone was adopted as it was set up: PhotonVox changes nothing on it."
        db.commit()
        return e.state
    try:
        loaded = credentials.load(db)
        if loaded is None:
            raise GdmsError(None, "not connected", transient=True)
        conn, creds = loaded
        client = client_factory(creds)
        if e.kind == "add":
            _add(db, e, phone, conn, client)
        else:
            _remove(db, e, phone, client)
        conn.last_ok_at, conn.last_error = now, ""
    except Waiting:
        db.rollback()
        e = db.get(Enrollment, enrollment_id)
        e.next_try_at = now + timedelta(seconds=WAIT_S)
    except StepFailed as err:
        db.rollback()
        e, phone = db.get(Enrollment, enrollment_id), db.get(Phone, phone.id)
        _fail(phone, e, err.code, err.message)
    except GdmsError as err:
        db.rollback()
        e, phone = db.get(Enrollment, enrollment_id), db.get(Phone, phone.id)
        log.warning("enrollment %s: GDMS %s (%s)", enrollment_id, err.code, "transient" if err.transient else "refused")
        e.attempts += 1
        if not err.transient:
            _fail(phone, e, f"gdms_{err.code}", errors.plain(err.code))
        elif e.attempts >= MAX_ATTEMPTS:
            _fail(phone, e, "gdms_unreachable", "PhotonVox could not reach GDMS after several tries. Try again in a few minutes.")
        else:
            e.next_try_at = now + timedelta(seconds=min(10 * 2 ** e.attempts, 600))
            e.error_code, e.error = "retrying", errors.plain(err.code)
    db.commit()
    return e.state


def run_due(db: Session, client_factory: ClientFactory = default_client) -> int:
    """The worker's job: every queued enrollment whose time has come, oldest first."""
    ids = db.execute(select(Enrollment.id).where(Enrollment.state == "queued", Enrollment.next_try_at <= utcnow())
                     .order_by(Enrollment.created_at)).scalars().all()
    for i in ids:
        run_one(db, i, client_factory)
    return len(ids)


# ---- status: GDMS (pulled, never taken from a push) and the engine ----

def _due(p: Phone, now: datetime) -> bool:
    if p.status_due_at is not None and p.status_due_at <= now:
        return True
    if p.gdms_checked_at is None:
        return True
    fresh = p.registered_at is None and p.created_at > now - timedelta(hours=1)
    return p.gdms_checked_at <= now - timedelta(seconds=FRESH_S if fresh else SETTLED_S)


def gdms_view(d: Dict[str, Any]) -> Dict[str, Any]:
    """What PhotonVox keeps of a device/list row (never its private address)."""
    return {"status": STATUS.get(d.get("status"), "unknown"), "account_status": ACCOUNT_STATUS.get(d.get("accountStatus"), "unknown"),
            "model": d.get("deviceType") or "", "firmware": d.get("firmwareVersion") or "", "public_ip": d.get("publicIp") or "",
            "last_config": d.get("lastTime") or "", "synchronized": d.get("isSynchronized") == 1}


def refresh_status(db: Session, client_factory: ClientFactory = default_client, connect: service.Connect = service.connect) -> int:
    """Ready phones that are due: GDMS's status by device/list (the push is only a notice to look sooner), then the engine's registrations
    through vox-agent's `live` (a Grandstream registration on the phone's extension). Returns how many phones were looked at."""
    now = utcnow()
    phones = [p for p in db.execute(select(Phone).where(Phone.state == "ready")).scalars().all() if _due(p, now)]
    if not phones:
        return 0
    loaded = credentials.load(db)
    if loaded is not None:
        conn, creds = loaded
        client = client_factory(creds)
        try:
            for p in phones:
                row = next((d for d in client.device_list(p.mac) if _bare(d.get("mac", "")) == p.mac), None)
                p.gdms = gdms_view(row) if row else {"status": "missing"}
                p.model = (row or {}).get("deviceType") or p.model
                if p.gdms["status"] == "online" and p.online_at is None:
                    p.online_at = now
                p.gdms_checked_at, p.status_due_at = now, None
            conn.last_ok_at, conn.last_error = now, ""
        except GdmsError as err:
            log.warning("phone status: GDMS %s", err.code)
            conn.last_error = errors.plain(err.code)
    by_system: Dict[uuid.UUID, List[Phone]] = {}
    for p in phones:
        if p.extension:
            by_system.setdefault(p.phone_system_id, []).append(p)
    for ps_id, group in by_system.items():
        ps = db.get(PhoneSystem, ps_id)
        try:
            eng, agent = connect(db.get(PbxInstance, ps.instance_id))
            try:
                regs = agent.live(ps.domain_name).get("registrations") or []
            finally:
                eng.dispose()
        except Exception as err:  # noqa: BLE001 - the engine unreadable: the phones' registration stays as last seen
            log.warning("phone status: the engine of %s did not answer: %s", ps_id, type(err).__name__)
            continue
        for p in group:
            p.registered = any(r.get("extension") == p.extension and "grandstream" in str(r.get("agent", "")).lower() for r in regs)
            if p.registered and p.registered_at is None:
                p.registered_at = now
    db.commit()
    return len(phones)


def notice(db: Session, macs: Iterable[str]) -> int:
    """A GDMS push named these devices: their status is looked at on the next pass (notify, then pull). Unknown MACs are ignored."""
    wanted = {m for m in macs if m}
    if not wanted:
        return 0
    rows = db.execute(select(Phone).where(Phone.mac.in_(wanted), Phone.state == "ready")).scalars().all()
    for p in rows:
        p.status_due_at = utcnow()
    db.commit()
    return len(rows)
