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

Removing a phone (the steps are recorded as they are done, in this order; every one is safe to run again; the memory and the password are app/phones/retire.py's;
the order is Connor's of 2026-12-20: the device is never deleted while its reset is still under way, because deleting it most likely orphaned the task):
  line_cleared       a phone PhotonVox may reset has the account taken off its line 1 in GDMS first (Connor, 2026-12-21: the reset is immediate and a phone that restarts blank while
                     GDMS holds its line fetches the old account again); a refusal never blocks the removal (the result says so); no other phone is touched, nothing recorded
  reset_requested    a phone PhotonVox enrolled is asked of GDMS for a factory reset (task type 2, immediate), while GDMS still has it; the task's id and the time are recorded
  user_unpublished   (with the user only) a version without the user is published: the extension and its voicemail box leave the engine (the writer removes what the
                     last publish wrote and this one does not), so the number is free and the password dies with the extension, at once like the new password below
  credential_done    the password the phone holds stops working, AT ONCE (it waits for nothing): a new random password for the extension when it stays and no other live
                     phone uses it (in the engine only: GDMS gets the extension's password when a new phone is enrolled to the user; the removal's own retry finishes it);
                     the user's removal above when the user goes too; otherwise nothing is changed and the result says why (a shared extension, one that was there before
                     PhotonVox)
  reset_checked      WAITS for the reset to finish: task/list until status 3, or another end state, or the task's five-minute window has passed, or the operator's limit
                     (330 s by default); an offline phone is waited for the same way unless the operator said --no-wait. Never blocks for ever, never fails the removal
  device_deleted     only then the device is deleted in GDMS (already gone counts as done)
  gdms_account_removed  after a new password only: the user is dissociated from GDMS by deleting the SIP account PhotonVox created for the extension (and its
                     record), so the removed phone cannot end up registered again and the next phone enrolled to the user gets a new account. Never blocks: an
                     account already gone counts as done, a refusal leaves it and the result says it still holds the old (dead) password; never an account
                     GDMS had before PhotonVox, never on a shared extension
and the phone is recorded removed. The outcome of all three (`enrollment.result`: `line`, `reset`, `credential`) is what the card tells the person. The user and their
extension stay for a phone alone; the GDMS account does not (a new password dissociates the user from it, above), and a new phone for them gets a new one. A phone that is adopted, or that PhotonVox neither enrolled nor took over (`Phone.converted_at`, the operator's conversion), or is a safety line, is removed without a
reset and without a new password (rules.leaving_refusal). Whether GDMS applies a reset to a phone that is offline is unproven (docs/GDMS.md section 9),
which is why the password, not the reset, is the guarantee.

Removing a phone and the user it was added with (`with_user`; only a user that enrollment created, never one that was there before, and only when
no other phone uses them): the unpublish (above) comes right after the reset is asked for, and after the device is deleted:
  account_deleted    the GDMS SIP account that enrollment created is deleted (an account GDMS already had is never touched)
  records            the stored password and PIN (engine_secret), the account's record and the phone's user link are cleaned up
A failure part way leaves the phone in its last state with the reason shown; Remove again (a new enrollment, which takes over the reset the earlier one
already asked for) continues where it stopped.

A phone system taken over in place (decision 32, docs/GDMS.md section 4b): its extensions are not PhotonVox's. A new user's extension is created
by the publish like any other. For an existing user, the extension's GDMS account is reused as it is (found by SIP user id on the phone system's
server; never edited or deleted here); only when GDMS has none is one created, with the password the engine holds, read through the adapter's one
function (app/engine/passwords.py) and kept nowhere (the hash only). A phone adopted from GDMS is never touched.
"""
from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit, crypto
from app.compiler.compile import CompileError, compile_plan
from app.config import settings
from app.db import SystemSession
from app.document.model import PhoneSystem as Document
from app.engine import passwords, service
from app.engine.agent import AgentError
from app.gdms import credentials, errors
from app.gdms.client import Credentials, GdmsClient
from app.gdms.errors import GdmsError
from app.models import (EngineSecret, Enrollment, GdmsConnection, GdmsSipAccount, GdmsSipServer, GdmsSite, PbxInstance, Phone, PhoneSystem,
                        PhoneSystemVersion, Site, Tenant, utcnow)
from app.phones import provider, rules
from app.phones.provider import GRANDSTREAM, ProviderError

log = logging.getLogger("photonvox.phones")
ClientFactory = Callable[[Credentials], GdmsClient]
MAX_ATTEMPTS = 8
NO_SUCH_ACCOUNT = (50025, 31000)        # GDMS's answers that mean it has no such account (the edit's and the delete's)
ACCOUNT_GONE = (None, *NO_SUCH_ACCOUNT)  # sip_account_delete's answers that mean the account is deleted (None), or GDMS has no such account (already gone)
WAIT_S = 10                 # how soon a step waiting for a publish (or a removal's wait for its reset, between the worker's slices) looks again
WORKER_SLICE_S = 30         # how long the worker waits for a reset in one go: it has one thread, so a long wait is taken up again a few seconds later (retire.watch)
LEASE_ADD_S, LEASE_REMOVE_S = 120, 300     # how long a run holds its enrollment (run_one's claim), renewed at every look while a removal waits (up to retire.RESET_WAIT_MAX, 330 s, for the reset)
TRANSPORTS = {"udp": 0, "tcp": 1, "tls": 2}
STATUS = {1: "online", 0: "offline", -1: "abnormal"}
ACCOUNT_STATUS = {1: "normal", 0: "none", -1: "abnormal"}
FRESH_S, SETTLED_S = 20, 300        # a phone not yet registered is looked at every 20 s for its first hour, then every 5 minutes


def default_client(creds: Credentials) -> GdmsClient:
    return GdmsClient(creds)


class LeaseLost(Exception):
    """A run's claim on its enrollment is no longer its own (another run took it after the lease ran out): it stops and leaves everything to that run."""


class Waiting(Exception):
    """A step cannot run yet (a publish is still under way); looked at again shortly, not counted as an attempt."""


class StepFailed(Exception):
    """A step stopped, said plainly. `retry` false: the message already says what has to happen before the person presses the button again, so a removal does
    not add its own "Remove it again to finish." (see `_fail`)."""

    def __init__(self, code: str, message: str, retry: bool = True) -> None:
        super().__init__(message)
        self.code, self.message, self.retry = code, message, retry


def secret_hash(value: str) -> str:
    """What is recorded of an account's password, to notice a rotated one: a keyed hash, never a plain one (an extension's password may be one a person chose
    by hand, and an unkeyed hash of that could be guessed against offline by anyone who read the database)."""
    return crypto.mac(value, "gdms-account")


def same_secret(stored: str, value: str) -> bool:
    """Whether `stored` records this password (the plain SHA-256 of the first version of this table is still recognized, so no account is edited for nothing)."""
    return stored in (secret_hash(value), hashlib.sha256(value.encode()).hexdigest())


# ---- the steps ----

def _published(db: Session, e: Enrollment, ps: PhoneSystem) -> None:
    what = "The new user's extension" if e.kind == "add" else "The removal of the user's extension"
    if e.wait_version is None:
        return
    v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                    PhoneSystemVersion.number == e.wait_version)).scalar_one()
    if v.state in ("ready", "superseded"):
        return
    if v.state == "failed":
        raise StepFailed("publish_failed", f"{what} could not be published: {v.error or 'the publish failed'}.")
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


def _adopted_site(db: Session, conn: GdmsConnection, tenant_id: uuid.UUID, site_id: uuid.UUID) -> Optional[GdmsSite]:
    """The GDMS site HUEPC's phones were adopted into (`gdms adopt` records it as the organization's own node, named "adopted"): a phone added at
    a site that holds adopted phones joins them there, in the one GDMS site, not in a second one beside it."""
    node = db.execute(select(GdmsSite).where(GdmsSite.connection_id == conn.id, GdmsSite.tenant_id == tenant_id, GdmsSite.site_id.is_(None),
                                             GdmsSite.name == "adopted")).scalar_one_or_none()
    here = db.execute(select(Phone.id).where(Phone.tenant_id == tenant_id, Phone.site_id == site_id, Phone.adopted.is_(True),
                                             Phone.state != "removed")).first()
    if node is None or here is None:
        return None
    row = GdmsSite(tenant_id=tenant_id, connection_id=conn.id, site_id=site_id, gdms_site_id=node.gdms_site_id, name="adopted")
    db.add(row)
    db.commit()
    return row


def _node(db: Session, client: GdmsClient, conn: GdmsConnection, tenant_id: uuid.UUID, site_id: Optional[uuid.UUID], name: str,
          parent: Optional[int]) -> int:
    q = select(GdmsSite).where(GdmsSite.connection_id == conn.id, GdmsSite.tenant_id == tenant_id)
    q = q.where(GdmsSite.site_id == site_id) if site_id else q.where(GdmsSite.site_id.is_(None))
    row = db.execute(q).scalar_one_or_none()
    if row is None and site_id is not None:
        row = _adopted_site(db, conn, tenant_id, site_id)
    if row is not None:
        return row.gdms_site_id
    try:
        gid = client.site_add(name, parent, "PhotonVox")
    except GdmsError as err:
        if err.code != 20008:               # "site same deep has exist name": made before, its record lost
            raise
        gid = _find_site(client.site_list(), name[:64], parent)
        if gid is None:
            raise StepFailed("gdms_site", f"GDMS has a site of that name that PhotonVox cannot find ({settings.photon_told}).")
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


def sip_password(db: Session, ps: PhoneSystem, extension: str, connect: service.Connect = service.connect) -> str:
    """The extension's SIP password: the one PhotonVox's adapter gave it when it created the extension (engine_secret, sealed), else the engine's
    own, read now through the adapter's one function for a managed domain (app/engine/passwords.py), for an extension that was hand-built and taken
    over in place. Never kept (the caller uses it and keeps only its hash), never logged, never in an error."""
    row = db.get(EngineSecret, (ps.id, f"extension:{extension}"))
    if row is not None:
        return crypto.unseal(row.sealed)
    eng, _agent = connect(db.get(PbxInstance, ps.instance_id))
    why = ""
    try:
        value = passwords.read(eng, str(ps.domain_uuid), extension)
    except passwords.PasswordError as err:
        log.warning("the engine's password for an extension of %s was not readable: %s", ps.id, err.kind)
        value, why = None, err.kind
    finally:
        eng.dispose()
    if value is None:
        if why in passwords.NO_FUNCTION:
            raise StepFailed("no_credential", f"PhotonVox holds no password for extension {extension}, and the phone system's engine needs a one-time setup by Photon before PhotonVox "
                             "can read it, so it cannot set up a GDMS account for it. Ask Photon to do the setup; try again after that.")
        if why:
            raise StepFailed("no_credential", f"PhotonVox cannot read extension {extension}'s SIP password from the phone system's engine ({why}), so it cannot set up a GDMS account for it. "
                             "Try again in a few minutes; if it keeps happening, ask Photon.")
        raise StepFailed("no_credential", f"PhotonVox cannot find extension {extension} on the phone system's engine (or it is not one PhotonVox manages), so it cannot set up "
                         "a GDMS account for it. Ask Photon to look at it; try again after that.")
    return value


def _find_account(client: GdmsClient, ps: PhoneSystem, extension: str) -> Optional[Dict[str, Any]]:
    return next((a for a in client.sip_account_list() if a.get("sipUserId") == extension and a.get("sipServer") == ps.domain_name), None)


def _account(db: Session, client: GdmsClient, conn: GdmsConnection, ps: PhoneSystem, server_id: int, extension: str, name: str,
             connect: service.Connect = service.connect) -> int:
    """The extension's GDMS SIP account, for the phone's line 1, and its id. Four cases:
    - recorded as `existing` (a hand-built extension's account that was in GDMS before PhotonVox): returned as it is, never edited;
    - recorded as `created` (PhotonVox made it): its password and name brought up to date when they changed; GDMS answering that it has no such account
      (50025, 31000: deleted by hand, as a removal's card asks when GDMS would not delete it) drops the stale record and goes on as when none is recorded;
    - not recorded, GDMS has one for this extension and PhotonVox holds the extension's password (PhotonVox created the extension, so the account is
      its own: a record lost after a try): edited to that password and recorded `created`;
    - not recorded, GDMS has one and PhotonVox holds no password (the extension was hand-built, taken over in place): recorded `existing`, returned
      as it is: the phone it already serves is untouched, and the new phone goes on the same account;
    - GDMS has none: created with the extension's password and the voicemail code (gdms.client.VOICEMAIL_ACCESS_NUMBER), recorded `created`.
    An account GDMS already had is never given the code here (it is not edited)."""
    row = db.get(GdmsSipAccount, (ps.id, extension, conn.id))
    if row is not None and row.origin == "existing":
        return row.gdms_account_id
    if row is not None:
        password = sip_password(db, ps, extension, connect)
        want = secret_hash(password)
        if same_secret(row.secret_hash, password) and row.display_name == name:
            return row.gdms_account_id
        try:
            client.sip_account_edit(row.gdms_account_id, server_id, extension, password, name)
            aid = row.gdms_account_id
        except GdmsError as err:
            if err.code not in NO_SUCH_ACCOUNT:      # (not ACCOUNT_GONE: its None is "deleted", and a GDMS that cannot be reached has code None)
                raise
            # GDMS has no such account any more (a removal's delete was refused, then someone deleted it by hand, as the card asks): the record is stale. Dropped,
            # and the account is found or made below, with the extension's password as it is now.
            db.delete(row)
            db.commit()
            row = None
    if row is None:
        found = _find_account(client, ps, extension)
        ours = db.get(EngineSecret, (ps.id, f"extension:{extension}")) is not None
        if found is not None and not ours:
            db.add(GdmsSipAccount(phone_system_id=ps.id, extension=extension, connection_id=conn.id, tenant_id=ps.tenant_id,
                                  gdms_account_id=int(found["id"]), secret_hash="", display_name=str(found.get("displayName") or "")[:100],
                                  origin="existing"))
            db.commit()
            return int(found["id"])
        password = sip_password(db, ps, extension, connect)
        want = secret_hash(password)
        if found is not None:
            aid = int(found["id"])
            client.sip_account_edit(aid, server_id, extension, password, name)
        else:
            try:
                aid = client.sip_account_add(server_id, extension, password, name)
            except GdmsError as err:
                if err.code != 31004:       # "the same SIP account already exists under this server": made between the list and the add
                    raise
                again = _find_account(client, ps, extension)
                if again is None:
                    raise StepFailed("gdms_account", f"GDMS has this extension's account but PhotonVox cannot find it ({settings.photon_told}).")
                aid = int(again["id"])
                client.sip_account_edit(aid, server_id, extension, password, name)
        row = GdmsSipAccount(phone_system_id=ps.id, extension=extension, connection_id=conn.id, tenant_id=ps.tenant_id, gdms_account_id=aid,
                             origin="created")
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


def _earlier_adds(db: Session, e: Enrollment, phone: Phone) -> List[Enrollment]:
    return list(db.execute(select(Enrollment).where(Enrollment.phone_id == phone.id, Enrollment.kind == "add", Enrollment.id != e.id)).scalars())


def _preexisting(db: Session, e: Enrollment, phone: Phone, device: Optional[Dict[str, Any]]) -> bool:
    """Whether GDMS already had this phone when PhotonVox first came to add it (not adopted, and in no site `gdms adopt` was pointed at): then PhotonVox did not
    put it there, and a Remove must never reset it (the phone may be a live office phone). Carried to every later try for the phone. Asked once per phone: an
    earlier try that got as far as adding the device makes any device found since its own."""
    earlier = _earlier_adds(db, e, phone)
    if any((x.result or {}).get("preexisting") for x in earlier):
        return True
    if any((x.result or {}).get("device_asked") or "device" in (x.steps or []) for x in earlier):
        return False
    return device is not None


def _claimable(db: Session, phone: Phone, device: Dict[str, Any]) -> None:
    """A phone GDMS already had (stock, or one set up by hand for another customer) is taken only by who holds it (December audit VOX-A-6): the serial number
    typed from the label is the one GDMS has, and it is in no other organization's GDMS site. A MAC address alone proves nothing. Staff hear of a refusal
    (the sentence names Photon: monitor/outbox.py `_enrollments`)."""
    elsewhere = db.execute(select(GdmsSite.id).where(GdmsSite.gdms_site_id == device.get("siteId"), GdmsSite.tenant_id != phone.tenant_id)).first() is not None
    if elsewhere or rules.normalize_serial(str(device.get("sn") or "")) != phone.serial:
        raise StepFailed("in_gdms", "This phone is already in Photon's device management, for someone else or under another serial number. Check the "
                         "serial number against the label. If it is right, contact Photon.", retry=False)


def refused(db: Session, phone: Phone) -> bool:
    """Whether GDMS had this phone before PhotonVox and no add ever got to take it: it is somebody else's, and removing the card here leaves it alone."""
    adds = db.execute(select(Enrollment).where(Enrollment.phone_id == phone.id, Enrollment.kind == "add")).scalars().all()
    return any((x.result or {}).get("preexisting") for x in adds) and not any("device" in (x.steps or []) for x in adds)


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


def _add(db: Session, e: Enrollment, phone: Phone, conn: GdmsConnection, client: GdmsClient, connect: service.Connect = service.connect) -> None:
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
        account_id = _account(db, client, conn, ps, server_id, user.extension, user.name, connect)
        phone.extension = user.extension
        mark("account")
    if not (e.result or {}).get("device_asked"):
        device = next((d for d in client.device_list(phone.mac) if _bare(d.get("mac", "")) == phone.mac), None)
        preexisting = _preexisting(db, e, phone, device)
        if preexisting:
            e.result = {**(e.result or {}), "preexisting": True}
            db.commit()             # recorded first, whatever is decided now: a Remove never resets it, nor deletes it when it was refused (`refused`)
        if preexisting and device is not None:
            _claimable(db, phone, device)
        e.result = {**(e.result or {}), "device_asked": True}
        db.commit()                 # recorded before the device is added: from here on, a device found in GDMS is the one this enrollment made
    _device(client, phone, site_gid, f"{user.extension} {user.name}" if user is not None else f"Unassigned {phone.mac[-6:]}")
    mark("device")
    if account_id is not None:
        _line(client, phone, account_id)
        mark("line")
    phone.state, phone.error_code, phone.error, phone.status_due_at = "ready", "", "", utcnow()
    e.state = "done"
    audit.record(db, actor_id=phone.created_by, actor_label=phone.created_by_label or "PhotonVox", actor_source="direct", action="phone.enrolled",
                 tenant_id=phone.tenant_id, target_type="phone", target_id=phone.id, mac=phone.mac, site=phone.site_id, user=phone.user_key)


def hand_built(ps: PhoneSystem, extension: str) -> bool:
    """Whether the extension's engine row is a hand-built one the takeover bound (its adoption id is not the one the builder derives from the phone system and the
    extension), as opposed to one PhotonVox created. A readoption that sees PhotonVox's own extension binds its derived id, so it still reads as PhotonVox's. Says
    nothing about whose password it holds: `original_extension` does."""
    bound = ((ps.adoption or {}).get("ids") or {}).get(f"extension:{extension}")
    return bound is not None and str(bound) != str(uuid.uuid5(ps.id, f"extension:{extension}"))


def holds_password(ps: PhoneSystem, extension: str) -> bool:
    """Whether PhotonVox holds a password for the extension: its `engine_secret` ("extension:<n>", sealed: generated for an extension PhotonVox built, or sealed by the
    operator's `manage-phones --apply`). Read as the system, in a session of its own, because the API's role has no grant on the table (the same read routes/devices.py
    makes for the app's credentials): a route asks it as much as the worker does. Only the label is read, never the value."""
    with SystemSession() as s:
        return s.get(EngineSecret, (ps.id, f"extension:{extension}")) is not None


def original_extension(ps: PhoneSystem, extension: str) -> bool:
    """Whether the extension was there before PhotonVox managed the phone system and PhotonVox still holds no password for it: a hand-built row (`hand_built`) with no
    sealed password (`holds_password`). The operator's `manage-phones --apply` seals the new password, so a converted extension is no longer original: its password is
    PhotonVox's, a removal re-keys it, and (no phone on it, nothing naming it) its user may be removed. The record is the evidence, never the absence of anything
    else; the operator's `--undo` deletes it and the extension is original again."""
    return hand_built(ps, extension) and not holds_password(ps, extension)


def user_removal_problem(db: Session, ps: PhoneSystem, phone: Phone, doc: Optional[Document], instance: Optional[PbxInstance] = None) -> str:
    """Why the document without this phone's user cannot be published, or "" (a ring group that names them, a menu or a number that rings them, or
    staff's hold: then the phone alone can still go, and the password it holds with it)."""
    if doc is None or phone.user_key not in doc.users:
        return ""
    if service.held(ps):
        return "Photon is preparing maintenance on this phone system. Remove the phone alone now; the user can go after the maintenance."
    live = doc.model_dump(mode="json")
    new = Document.model_validate({**live, "users": {k: v for k, v in live["users"].items() if k != phone.user_key}})
    try:
        compile_plan(new, service.context(db, ps, instance or db.get(PbxInstance, ps.instance_id)))
    except CompileError as err:
        return f"{err.problems[0].path}: {err.problems[0].message}" if err.problems else str(err)
    return ""


def _published_doc(db: Session, ps: PhoneSystem) -> Optional[Document]:
    v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                    PhoneSystemVersion.number == ps.published_version)).scalar_one_or_none()
    return Document.model_validate(v.document) if v else None


def voicemail_messages(db: Session, ps: PhoneSystem, extension: str, connect: service.Connect, instance: Optional[PbxInstance] = None) -> Optional[int]:
    """How many voicemail messages the extension's box holds on the engine, or None when that cannot be read (the adapter's login may not read
    the table). The adapter removes the box, never its messages, so a box with messages is not removed with its user. `instance`: the engine's record
    when the caller (a request, whose own session may not see it) already holds it."""
    try:
        eng, _agent = connect(instance if instance is not None else db.get(PbxInstance, ps.instance_id))
        try:
            with eng.connect() as conn:
                return int(conn.execute(text("select count(*) from v_voicemail_messages m join v_voicemails v on v.voicemail_uuid = m.voicemail_uuid "
                                             "where v.domain_uuid = cast(:d as uuid) and v.voicemail_id = :e"), {"d": str(ps.domain_uuid), "e": extension}).scalar())
        finally:
            eng.dispose()
    except Exception as err:  # noqa: BLE001 - not readable here: the removal goes on (the box's messages are left for staff to see)
        log.warning("voicemail messages of an extension of %s were not counted: %s", ps.id, type(err).__name__)
        return None


def _requester(e: Enrollment, phone: Phone) -> Tuple[Optional[uuid.UUID], str, str]:
    """Who asked for this removal, as (id, label, source) for the publish and the audit records: the person (or the operator's command) that pressed Remove,
    never the person who happened to add the phone. A removal queued before the request was recorded falls back to the phone's adder."""
    if e.requested_by_label:
        return e.requested_by, e.requested_by_label, "direct" if e.requested_by else "platform"
    return phone.created_by, phone.created_by_label or "PhotonVox", "direct"


def stopped_with_user(db: Session, phone: Phone) -> bool:
    """Whether the phone's last removal was a removal with its user that stopped AFTER the user left the phone system (the point of no return for the user):
    pressing plain Remove then must still finish the user's removal (their GDMS account, sealed secrets and records), or they would be left behind."""
    last = db.execute(select(Enrollment).where(Enrollment.phone_id == phone.id).order_by(Enrollment.created_at.desc())).scalars().first()
    return bool(last is not None and last.kind == "remove" and last.state == "failed" and last.with_user and "user_unpublished" in (last.steps or []))


def _drop_from_draft(ps: PhoneSystem, phone: Phone) -> None:
    """The user this phone's enrollment added, out of the builder's draft too (the add wrote them there so the builder showed them): left there, the next
    publish of the draft would create their extension again."""
    draft = dict(ps.draft or {})
    dusers = dict(draft.get("users") or {})
    if phone.user_key in dusers and dusers[phone.user_key].get("extension") == phone.extension:
        del dusers[phone.user_key]
        ps.draft, ps.draft_updated_at = {**draft, "users": dusers}, utcnow()


def check_user_removable(db: Session, ps: PhoneSystem, phone: Phone, doc: Optional[Document], connect: service.Connect) -> None:
    """What stops the user's removal before anything is deleted: a voicemail box with messages (the adapter removes the box, not its messages), or
    something in the phone system that still names them. StepFailed with the plain reason; nothing when the user is not in the document any more."""
    if doc is None or phone.user_key not in doc.users:
        return
    left = voicemail_messages(db, ps, phone.extension or "", connect)
    if left:
        raise StepFailed("voicemail_not_empty", f"The user's voicemail box holds {left} message(s), which the phone system's adapter cannot remove. "
                         "Have them played or deleted first, or remove the phone alone.")
    problem = user_removal_problem(db, ps, phone, doc)
    if problem:
        raise StepFailed("user_in_use", f"The user cannot be removed: {problem}")


def _unpublish_user(db: Session, e: Enrollment, ps: PhoneSystem, phone: Phone, connect: service.Connect = service.connect) -> None:
    """The user out of the published phone system: a version without them is queued once, then waited for. When they are not in the published document
    (an earlier try of this removal got that far, or their add never published) only the builder's draft is cleaned."""
    doc = _published_doc(db, ps)
    if doc is None or phone.user_key not in doc.users:
        _drop_from_draft(ps, phone)
        return
    if e.wait_version is None:
        if service.busy(db, ps):
            raise Waiting()
        check_user_removable(db, ps, phone, doc, connect)
        name = doc.users[phone.user_key].name
        live = doc.model_dump(mode="json")
        users = {k: v for k, v in live["users"].items() if k != phone.user_key}
        who_id, who_label, _source = _requester(e, phone)
        try:
            v = service.queue(db, ps, Document.model_validate({**live, "users": users}).model_dump(mode="json"), who_id, who_label, f"user {name} removed with their phone")
            e.wait_version = v.number
            _drop_from_draft(ps, phone)
            db.commit()      # the version is queued and recorded on the enrollment at once: the next look waits for it, never queues a second
        except IntegrityError:
            db.rollback()
            raise Waiting() from None
        raise Waiting()
    _published(db, e, ps)


def check_with_user(db: Session, e: Enrollment, ps: PhoneSystem, phone: Phone, connect: service.Connect, begun: bool) -> None:
    """A removal with the user is re-checked at the moment it runs, not trusted from the request: what it is allowed to take, and (until it has `begun`)
    every refusal the user's removal can meet, before anything irreversible. StepFailed with the reason."""
    if not e.with_user:
        return
    others = db.execute(select(Phone.id).where(Phone.phone_system_id == ps.id, Phone.user_key == phone.user_key, Phone.id != phone.id,
                                               Phone.state != "removed")).first()
    if (not phone.created_user or phone.user_key is None or not phone.extension or others is not None
            or original_extension(ps, phone.extension)):
        raise StepFailed("user_not_removable", "This user is not removed with the phone: they were there before it, or another phone uses them.")
    if not begun:
        check_user_removable(db, ps, phone, _published_doc(db, ps), connect)


def drop_secrets(db: Session, ps: PhoneSystem, extension: Optional[str]) -> None:
    """The stored password and PIN of an extension that left with its user."""
    for label in (f"extension:{extension}", f"voicemail:{extension}"):
        secret = db.get(EngineSecret, (ps.id, label))
        if secret is not None:
            db.delete(secret)


def _delete_account(db: Session, client: GdmsClient, conn: GdmsConnection, ps: PhoneSystem, phone: Phone) -> None:
    """The GDMS account this enrollment created. An account GDMS already had (`existing`), or none recorded, is never touched."""
    row = db.get(GdmsSipAccount, (ps.id, phone.extension or "", conn.id))
    if row is None:
        return
    if row.origin != "created":
        raise StepFailed("account_not_ours", "GDMS already had this extension's account before PhotonVox, so it is not deleted here.")
    code = client.sip_account_delete(row.gdms_account_id)
    if code not in ACCOUNT_GONE:             # deleted; or GDMS has no such account (already gone)
        raise StepFailed(f"gdms_{code}", errors.plain(code))
    db.delete(row)


def _remove(db: Session, e: Enrollment, phone: Phone, conn: GdmsConnection, client: GdmsClient, connect: service.Connect = service.connect,
            renew: Callable[[], None] = lambda: None, slice_s: Optional[float] = None) -> None:
    from app.phones import retire       # here, not at the top: retire imports convert, which imports this module
    retire.inherit(db, e, phone, client)        # a Remove again (a new enrollment) goes on from the reset an earlier one already asked for
    done: List[str] = list(e.steps or [])

    def mark(step: str) -> None:     # (every step is run only when it is not recorded yet)
        done.append(step)
        e.steps = list(done)
        db.commit()      # recorded at once: a later failure must not forget what GDMS and the engine now hold

    ps = db.get(PhoneSystem, phone.phone_system_id)
    # Nothing irreversible before every refusal the user's removal can meet has been looked at (the line is cleared and the reset asked for next).
    check_with_user(db, e, ps, phone, connect, begun="line_cleared" in done or "reset_requested" in done)
    leave = retire.leaving(db, ps, phone, bool(e.with_user), _published_doc(db, ps) if "user_unpublished" not in done else None)
    who_id, who_label, who_source = _requester(e, phone)
    # The order (Connor, 2026-12-20 and 2026-12-21; docs/GDMS.md section 9): the phone's line 1 is cleared in GDMS (a phone PhotonVox may reset: the reset is immediate, and a phone
    # that restarts blank would fetch the old account again); the reset is asked for while GDMS has the device; the credential is killed at once; the reset is waited for;
    # only then is the device deleted. (A removal pressed again takes the earlier one's steps over: `retire.inherit`: GDMS is not asked for a second reset or line clearing.)
    extension, user_key = phone.extension, phone.user_key

    def kill_credential() -> None:
        if e.with_user and "user_unpublished" not in done:  # the user's extension leaves the engine: for this removal that is the credential dying
            _unpublish_user(db, e, ps, phone, connect)
            mark("user_unpublished")
        if "credential_done" not in done:           # the guarantee: whatever the reset comes to, the password the phone holds stops working (or the result says why not)
            retire.credential(db, e, ps, phone, conn, connect, leave, mark, {"actor_id": who_id, "actor_label": who_label, "actor_source": who_source})

    try:
        if "line_cleared" not in done:
            retire.clear_line(e, phone, client, leave, mark)        # first: the reset task is immediate (nothing is called for a phone PhotonVox may not reset, and nothing is recorded)
        if "reset_requested" not in done:
            retire.request(e, phone, client, leave, mark)
    except GdmsError:                               # GDMS did not answer the clearing or the request for the reset: the password is killed anyway, it does not depend on GDMS (the removal is tried again)
        kill_credential()
        raise
    kill_credential()
    if "reset_checked" not in done:                 # the wait: from the recorded time the reset was asked, so a restart goes on where it was; the lease is renewed at every look
        retire.wait(db, e, phone, client, mark, renew, slice_s)
    if "device_deleted" not in done and not refused(db, phone):
        code = client.device_delete(phone.mac)
        if code not in (None, 30000, 30014, 50025):     # deleted; or GDMS has no such device (already gone)
            raise StepFailed(f"gdms_{code}", errors.plain(code))
        mark("device_deleted")
    if e.with_user and "account_deleted" not in done:
        _delete_account(db, client, conn, ps, phone)
        mark("account_deleted")
    if e.with_user and "records" not in done:
        drop_secrets(db, ps, extension)
        mark("records")
    if "gdms_account_removed" not in done:          # after a new password, the user is dissociated from GDMS: the account PhotonVox made is deleted (the removal never waits on it)
        retire.account(db, e, ps, phone, conn, client, connect, mark)
    e.state = "done"
    phone.state, phone.removed_at, phone.error_code, phone.error = "removed", utcnow(), "", ""
    audit.record(db, actor_id=who_id, actor_label=who_label, actor_source=who_source, action="phone.removed_in_gdms",
                 tenant_id=phone.tenant_id, target_type="phone", target_id=phone.id, mac=phone.mac,
                 reset=(e.result or {}).get("reset", {}).get("code", ""), password=(e.result or {}).get("credential", {}).get("code", ""),
                 account=(e.result or {}).get("account", {}).get("code", ""))
    if e.with_user:
        audit.record(db, actor_id=who_id, actor_label=who_label, actor_source=who_source, action="phone.user_removed",
                     tenant_id=phone.tenant_id, target_type="phone", target_id=phone.id, user=user_key, extension=extension)


# ---- running them ----

def _fail(phone: Phone, e: Enrollment, code: str, message: str, retry: bool = True) -> None:
    if e.kind == "remove" and phone.state == "removed":     # the removal is already recorded (another run finished it): a late failure never brings the phone back
        return
    e.state, e.error_code, e.error = "failed", code[:40], message
    phone.error_code, phone.error = code[:40], message if e.kind == "add" else f"Removal stopped: {message}{' Remove it again to finish.' if retry else ''}"
    phone.state = "failed" if e.kind == "add" else "ready"


class _Connected:
    """GDMS, ready for one enrollment (provider.Session)."""

    def __init__(self, conn: GdmsConnection, client: GdmsClient) -> None:
        self.conn, self.client = conn, client

    def add(self, db: Session, e: Enrollment, phone: Phone, connect: service.Connect) -> None:
        _add(db, e, phone, self.conn, self.client, connect)

    def remove(self, db: Session, e: Enrollment, phone: Phone, connect: service.Connect, renew: Callable[[], None], slice_s: Optional[float]) -> None:
        _remove(db, e, phone, self.conn, self.client, connect, renew, slice_s)

    def worked(self, now: datetime) -> None:
        self.conn.last_ok_at, self.conn.last_error = now, ""


class _Gdms:
    """Grandstream's phones: GDMS holds their settings (provider.Provider)."""
    vendor = GRANDSTREAM

    def open(self, db: Session, client_factory: ClientFactory) -> _Connected:
        loaded = credentials.load(db)
        if loaded is None:
            raise GdmsError(None, "not connected", transient=True)
        return _Connected(loaded[0], client_factory(loaded[1]))

    def look(self, db: Session, phones: List[Phone], shared: Set[Tuple[uuid.UUID, Optional[str]]], now: datetime, client_factory: ClientFactory) -> Dict[uuid.UUID, bool]:
        """GDMS's status of each phone by device/list, and for one on a shared extension GDMS's word on its own line 1."""
        line_up: Dict[uuid.UUID, bool] = {}
        loaded = credentials.load(db)
        if loaded is None:
            return line_up
        conn, creds = loaded
        client = client_factory(creds)
        try:
            for p in phones:
                row = next((d for d in client.device_list(p.mac) if _bare(d.get("mac", "")) == p.mac), None)
                p.gdms = gdms_view(row) if row else {"status": "missing"}
                p.model = (row or {}).get("deviceType") or p.model
                if p.gdms["status"] == "online" and p.online_at is None:
                    p.online_at = now
                if row and (p.phone_system_id, p.extension) in shared:
                    line_up[p.id] = _line_up(client, p)
                p.gdms_checked_at, p.status_due_at = now, None
            conn.last_ok_at, conn.last_error = now, ""
        except GdmsError as err:
            log.warning("phone status: GDMS %s", err.code)
            conn.last_error = errors.plain(err.code)
        return line_up


GDMS = _Gdms()


def run_one(db: Session, enrollment_id: uuid.UUID, client_factory: ClientFactory = default_client, connect: service.Connect = service.connect,
            slice_s: Optional[float] = None) -> str:
    """One enrollment's steps, as far as they go now. Returns its state. Commits. `slice_s`: the worker's (`run_due`): a removal's wait for its reset is left after that
    many seconds and taken up again a few seconds later; the API's request and the operator's command wait it out."""
    e = db.get(Enrollment, enrollment_id)
    if e is None or e.state != "queued":
        return e.state if e else "missing"
    now = utcnow()
    # The claim: the one run that moves the enrollment's next_try_at out past the longest it can take owns it (the API's background task, the worker's tick and the
    # operator's command all come here). A removal waits for the reset for up to 330 s and renews its lease at every look (`renew`), so the lease is short: a run that dies
    # leaves it to run out (5 minutes at most), then the worker goes on, from the time the reset was asked for.
    lease = timedelta(seconds=LEASE_REMOVE_S if e.kind == "remove" else LEASE_ADD_S)
    held = now + lease
    claimed = db.execute(update(Enrollment).where(Enrollment.id == enrollment_id, Enrollment.state == "queued", Enrollment.next_try_at <= now)
                         .values(next_try_at=held)).rowcount
    db.commit()
    e = db.get(Enrollment, enrollment_id, populate_existing=True)
    if claimed != 1:
        return e.state

    def renew() -> None:
        """A removal that waits for the reset looks again and again for minutes: each look moves the lease out again (compare and set on the value this run holds), so
        the lease never runs out under a run that is still working, and one that does not find its own value any more has lost the enrollment and stops."""
        nonlocal held
        again = utcnow() + lease
        if db.execute(update(Enrollment).where(Enrollment.id == enrollment_id, Enrollment.state == "queued", Enrollment.next_try_at == held)
                      .values(next_try_at=again)).rowcount != 1:
            db.rollback()
            raise LeaseLost()
        db.commit()
        held = again

    phone = db.get(Phone, e.phone_id, populate_existing=True)
    if phone.adopted:       # the routes never queue one: a second line, since nothing may be pushed to an adopted phone, and the phone is untouched
        e.state, e.error_code, e.error = "failed", "adopted", rules.ADOPTED_SENTENCE
        db.commit()
        return e.state
    try:
        session = provider.of(phone.vendor).open(db, client_factory)
        if e.kind == "add":
            session.add(db, e, phone, connect)
        else:
            session.remove(db, e, phone, connect, renew, slice_s)
        session.worked(now)
    except LeaseLost:
        db.rollback()
        return db.get(Enrollment, enrollment_id, populate_existing=True).state
    except Waiting:
        db.rollback()
        e = db.get(Enrollment, enrollment_id)
        e.next_try_at = utcnow() + timedelta(seconds=WAIT_S)
    except StepFailed as err:
        db.rollback()
        e, phone = db.get(Enrollment, enrollment_id), db.get(Phone, phone.id)
        _fail(phone, e, err.code, err.message, err.retry)
    except ProviderError as err:
        db.rollback()
        e, phone = db.get(Enrollment, enrollment_id), db.get(Phone, phone.id)
        log.warning("enrollment %s: %s %s (%s)", enrollment_id, err.who, err.code, "transient" if err.transient else "refused")
        e.attempts += 1
        if not err.transient:
            _fail(phone, e, err.tag(), err.sentence())
        elif e.attempts >= MAX_ATTEMPTS:
            _fail(phone, e, *err.gave_up())
        else:
            e.next_try_at = utcnow() + timedelta(seconds=min(10 * 2 ** e.attempts, 600))
            e.error_code, e.error = "retrying", err.sentence()
    db.commit()
    return e.state


def run_due(db: Session, client_factory: ClientFactory = default_client, connect: service.Connect = service.connect) -> int:
    """The worker's job: every queued enrollment whose time has come, oldest first. A removal waiting for its reset is looked at for `WORKER_SLICE_S` at a time, so the
    worker's one thread is not held for minutes (a removal the API started waits it out on its own thread)."""
    ids = db.execute(select(Enrollment.id).where(Enrollment.state == "queued", Enrollment.next_try_at <= utcnow())
                     .order_by(Enrollment.created_at)).scalars().all()
    for i in ids:
        run_one(db, i, client_factory, connect, WORKER_SLICE_S)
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


def _line_up(client: GdmsClient, p: Phone) -> bool:
    """GDMS's word for whether the phone's line 1 is registered (device/account/status: "Up")."""
    line = next((x for x in client.account_status(p.mac).get("sipAccountInfoList") or [] if x.get("account") == 1), None)
    return bool(line and line.get("accountStatus") == "Up")


def refresh_status(db: Session, client_factory: ClientFactory = default_client, connect: service.Connect = service.connect) -> int:
    """Ready phones that are due: what each one's provider knows of it (GDMS's status by device/list; the push is only a notice to look sooner), then the
    engine's registrations through vox-agent's `live` (one by a phone of the same make, on the phone's extension). Returns how many phones were looked at.

    A phone on an extension that another live phone also uses (a second phone for the same user) cannot be told from the other by the engine's
    registrations, which name the extension and the make, not the device: such a phone counts as registered when GDMS also says its own line 1
    is Up."""
    now = utcnow()
    phones = [p for p in db.execute(select(Phone).where(Phone.state == "ready")).scalars().all() if _due(p, now)]
    if not phones:
        return 0
    live = db.execute(select(Phone.phone_system_id, Phone.extension).where(Phone.state != "removed", Phone.extension.is_not(None))).all()
    shared = {k for k in {(r[0], r[1]) for r in live} if sum(1 for r in live if (r[0], r[1]) == k) > 1}
    line_up: Dict[uuid.UUID, bool] = {}
    for vendor in sorted({p.vendor for p in phones}):
        line_up.update(provider.of(vendor).look(db, [p for p in phones if p.vendor == vendor], shared, now, client_factory))
    by_system: Dict[uuid.UUID, List[Phone]] = {}
    for p in phones:
        if p.extension:
            by_system.setdefault(p.phone_system_id, []).append(p)
    silent: Set[uuid.UUID] = set()             # engines that did not answer: not asked again this round, so one costs the round one wait
    for ps_id, group in by_system.items():
        ps = db.get(PhoneSystem, ps_id)
        if ps.instance_id in silent:
            continue
        try:
            eng, agent = connect(db.get(PbxInstance, ps.instance_id))
            try:
                regs = agent.live(ps.domain_name).get("registrations") or []
            finally:
                eng.dispose()
        except Exception as err:  # noqa: BLE001 - the engine unreadable: the phone's registration stays as last seen
            log.warning("phone status: the engine of %s did not answer: %s", ps_id, type(err).__name__)
            if not isinstance(err, AgentError):          # (an AgentError is an answer: a refusal about this phone system)
                silent.add(ps.instance_id)
            continue
        for p in group:
            seen = any(r.get("extension") == p.extension and p.vendor in str(r.get("agent", "")).lower() for r in regs)       # (its User-Agent names its maker)
            p.registered = seen and (line_up.get(p.id, False) if (ps_id, p.extension) in shared else True)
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
