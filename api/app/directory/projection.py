"""Our read-only copy of the PhotonID directory, as the reference client's `Projection` (photonid_directory_client/projection.py has the rules).

Only the system role writes these tables. The copy is eventually consistent and order-tolerant: the four kinds arrive in the order the directory
changed them, page by page, so no foreign keys tie them together (migration 0002 drops them). Every method is idempotent. Nothing is hard-deleted that
PhotonVox's own data will point at: an organization that is no longer entitled is marked `removed` (its access rows and integration tokens end,
its history stays), as are sites; a person who is removed is deactivated and loses all access. An archived organization is also `removed`, with
its access rows kept for when it comes back; app/deps.py serves a `removed` organization to nobody but Photon staff, and a `suspended` one read
only.

Removals also end the PhotonVox app's right to call (docs/A1-PLAN.md §8.5; app/gateway/hooks.py), in the same transaction: a person removed
or made inactive, a person's access to an organization removed (or a role this build does not know), and an organization removed or archived
sign their devices out and end their links; a change between active and suspended marks the organization's phone system due for its gateway.
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, Iterable, Iterator, List, Optional

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app import audit
from app.gateway import hooks, sync as gateway
from app.models import Access, IntegrationToken, Person, Site, SyncState, Tenant, utcnow
from app.roles import ROLES
from photonid_directory_client.projection import Doc, Projection, signed_out_before


class BadDocument(Exception):
    """A document the directory sent that we cannot store (a malformed id or time). The batch is rolled back; the error is kept in `sync_state`."""


def _uuid(value: Any) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError as e:
        raise BadDocument(f"not a UUID: {str(value)[:40]!r}") from e


def _when(value: Optional[str]) -> Optional[datetime]:
    if value is None:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as e:
        raise BadDocument(f"not a time: {value[:40]!r}") from e


# Photon's own partner in the directory: every member of it, in any role, is Photon staff (decided 2026-11-13, as in PhotonConsole).
PHOTON_PARTNER = "photon"


def staff_flags(doc: Doc) -> tuple:
    """(is_staff, is_platform_admin) from a person document. Photon staff are the platform administrators and every member, in any role, of partner
    Photon. A document from before the directory sent these fields, or a malformed one, gives neither (the client's contract)."""
    is_platform_admin = doc.get("platform_admin") is True
    partners = doc.get("partners") if isinstance(doc.get("partners"), list) else []
    in_photon = any(isinstance(p, dict) and p.get("slug") == PHOTON_PARTNER for p in partners)
    return is_platform_admin or in_photon, is_platform_admin


def _text(value: Any, limit: int) -> str:
    """A display string cut to what its column holds, without the NUL characters Postgres refuses: the directory stores these unbounded, and one
    over-long name must not stop the copy for every organization (December audit PID-8)."""
    return str(value or "").replace("\x00", "")[:limit]


def _fits(value: Any, limit: int, fallback: Any) -> Any:
    """An identifier or an address, which cannot be cut (a cut one is another one): kept when its column can hold it, otherwise `fallback`."""
    return value if value is None or (len(str(value)) <= limit and "\x00" not in str(value)) else fallback


def _scope(scope: Dict[str, Any]) -> tuple:
    """(whole organization?, site ids) from the directory's {"type": "all"} | {"type": "sites", "site_ids": [...]}."""
    if scope.get("type") == "all":
        return True, []
    return False, [_uuid(s) for s in scope["site_ids"]]


class DbProjection(Projection):
    def __init__(self, db: Session) -> None:
        self.db = db

    # -- the cursor (one row, kept with the sync's own bookkeeping) -------------------------------------------------------------------------------

    def _state(self) -> SyncState:
        state = self.db.get(SyncState, 1)
        if state is None:
            state = SyncState(id=1, cursor=0)
            self.db.add(state)
            self.db.flush()
        return state

    def get_cursor(self) -> int:
        state = self._state()
        return int(state.cursor) if state.keeps_sign_outs else 0        # (models.py: 0 is "from the beginning")

    def set_cursor(self, cursor: int) -> None:
        state = self._state()
        state.cursor, state.keeps_sign_outs = cursor, True

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """A page and its cursor commit together or not at all: a savepoint inside the pull's own transaction."""
        with self.db.begin_nested():
            yield
            self.db.flush()

    # -- upserts ------------------------------------------------------------------------------------------------------------------------------------

    def upsert_organization(self, doc: Doc) -> None:
        tid = _uuid(doc["id"])
        row = self.db.get(Tenant, tid)
        if row is None:
            row = Tenant(id=tid)
            self.db.add(row)
        row.name, row.plan_key, row.home_region = _text(doc["name"], 200), _text(doc.get("plan_key"), 60), _fits(doc["home_region"], 40, "us-east")
        # The address (/org/<slug>/): a document from before the directory sent it keeps none until the next pull.
        row.slug, row.former_slugs = _fits(doc.get("slug") or None, 63, None), sorted(doc.get("former_slugs") or [])
        row.partner_id = _uuid(doc["partner_id"]) if doc.get("partner_id") else None
        row.products = sorted(doc.get("products") or [])
        row.demo = doc.get("demo") is True            # documents from before the directory sent it are not demos
        # An archived organization is not ours to serve: its access rows are kept (for when it comes back), but the tenant is "removed" like one
        # that lost its entitlement, and app/deps.py serves it to nobody but Photon staff.
        status = {"active": "active", "suspended": "suspended"}.get(doc["status"], "removed")
        changed, row.status = row.status != status, status
        self.db.flush()
        if status == "removed":
            hooks.org_removed(self.db, tid)           # its devices signed out, links ended, codes canceled (idempotent)
        elif changed:
            gateway.bump_organization(self.db, tid)   # the snapshot's status: a suspended organization's devices keep calling

    def upsert_site(self, doc: Doc) -> None:
        sid = _uuid(doc["id"])
        row = self.db.get(Site, sid)
        if row is None:
            row = Site(id=sid)
            self.db.add(row)
        # (a slug its column cannot hold: the site's id, which is unique too)
        row.tenant_id, row.slug, row.name = _uuid(doc["organization_id"]), _fits(doc["slug"], 80, str(sid)), _text(doc["name"], 200)
        row.address, row.timezone = _text(doc.get("address"), 2000), _fits(doc.get("timezone") or "UTC", 64, "UTC")
        row.latitude, row.longitude = doc.get("latitude"), doc.get("longitude")
        row.status = "active" if doc["status"] == "active" else "removed"
        self.db.flush()

    def upsert_person(self, doc: Doc) -> None:
        pid = _uuid(doc["id"])
        row = self.db.get(Person, pid)
        if row is None:
            row = Person(id=pid)
            self.db.add(row)
        # (a `sub` its column cannot hold could never be matched at sign-in, and a cut address is somebody else's: neither is kept)
        row.sub, row.name, row.email = _fits(doc.get("sub") or None, 200, None), _text(doc.get("name"), 200), _fits(doc.get("email") or "", 320, "")
        row.active = doc["status"] == "active"
        self._set_flags(row, *staff_flags(doc))
        before, row.signed_out_before = row.signed_out_before, signed_out_before(doc, row.signed_out_before)
        self.db.flush()
        if not row.active:
            hooks.person_removed(self.db, pid)        # their links end and their devices are signed out (idempotent)
        elif row.signed_out_before != before:
            hooks.person_signed_out(self.db, pid, row.signed_out_before)     # a lost phone stops ringing, and can call nobody

    def _set_flags(self, row: Person, is_staff: bool, is_platform_admin: bool) -> None:
        """Staff and platform admin come from the directory only. A change is audited: it widens or narrows what someone may do across every
        organization."""
        before = (bool(row.is_staff), bool(row.is_platform_admin))
        row.is_staff, row.is_platform_admin = is_staff, is_platform_admin
        if before != (is_staff, is_platform_admin):
            audit.record(self.db, actor_id=None, actor_label="directory", actor_source="directory", action="directory.staff_flags",
                         target_type="person", target_id=row.id, email=row.email, is_staff=is_staff, is_platform_admin=is_platform_admin)

    def upsert_access(self, doc: Doc) -> None:
        pid, tid = _uuid(doc["person_id"]), _uuid(doc["organization_id"])
        if doc["role"] not in ROLES:
            # A role this build does not know (retired, or from a newer catalog): no access, and never a guess at what it meant.
            self.db.execute(delete(Access).where(Access.person_id == pid, Access.tenant_id == tid))
            hooks.access_removed(self.db, pid, tid)
            return
        all_, sites = _scope(doc["scope"])
        others: List[Dict[str, Any]] = [{"role": o["role"], "scope": o["scope"], "source": o["source"]} for o in doc.get("others") or [] if o["role"] in ROLES]
        for o in others:
            _scope(o["scope"])        # validates the ids now, so a bad one fails the batch here and not on a later read
        row = self.db.get(Access, (pid, tid))
        if row is None:
            row = Access(person_id=pid, tenant_id=tid)
            self.db.add(row)
        row.role, row.scope_all, row.site_ids = doc["role"], all_, sites
        row.source, row.expires_at, row.others = doc["source"], _when(doc.get("expires_at")), others
        self.db.flush()

    # -- removals -----------------------------------------------------------------------------------------------------------------------------------

    def remove(self, kind: str, key: str) -> None:
        if kind == "organization":
            tid = _uuid(key)
            self.db.execute(update(Tenant).where(Tenant.id == tid).values(status="removed"))
            self.db.execute(delete(Access).where(Access.tenant_id == tid))
            self.db.execute(update(Site).where(Site.tenant_id == tid).values(status="removed"))
            # Its integration tokens end with it (audit XP-1): a token kept by a former admin no longer reads its door stations.
            self.db.execute(update(IntegrationToken).where(IntegrationToken.tenant_id == tid, IntegrationToken.revoked_at.is_(None))
                            .values(revoked_at=utcnow()))
            hooks.org_removed(self.db, tid)
        elif kind == "site":
            self.db.execute(update(Site).where(Site.id == _uuid(key)).values(status="removed"))
        elif kind == "person":
            pid = _uuid(key)
            self.db.execute(update(Person).where(Person.id == pid).values(active=False))
            row = self.db.get(Person, pid)
            if row is not None:
                self._set_flags(row, False, False)
            self.db.execute(delete(Access).where(Access.person_id == pid))
            hooks.person_removed(self.db, pid)
        else:
            person, _, org = key.partition(":")
            self.db.execute(delete(Access).where(Access.person_id == _uuid(person), Access.tenant_id == _uuid(org)))
            hooks.access_removed(self.db, _uuid(person), _uuid(org))
        self.db.flush()

    def known_keys(self, kind: str) -> Iterable[str]:
        if kind == "organization":
            return [str(i) for i in self.db.execute(select(Tenant.id).where(Tenant.status != "removed")).scalars()]
        if kind == "site":
            return [str(i) for i in self.db.execute(select(Site.id).where(Site.status != "removed")).scalars()]
        if kind == "person":
            return [str(i) for i in self.db.execute(select(Person.id).where(Person.active.is_(True))).scalars()]
        return [f"{p}:{t}" for p, t in self.db.execute(select(Access.person_id, Access.tenant_id)).all()]
