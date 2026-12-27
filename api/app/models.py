"""PhotonVox data model.

The first block is the **directory copy**: organizations, sites, people and their effective access as the PhotonID directory sent them
(`~/projects/photon-suite/ARCHITECTURE.md` §5). Only the sync (the system role) writes it; everything else reads it. The organization is still
called a tenant here, holding the directory's organization id, so RLS and code read like the sister products. The four kinds arrive in any order,
so there are no foreign keys between them (PhotonGuard learned this, its migration 0002).

The second block is PhotonVox's own: the audit log, the engines (instances), phone systems with their versions, what each publish wrote on its
engine (engine objects, engine secrets) and emergency locations. Phones and the rest arrive with the build steps that need them (BUILD-GUIDE §5). Every tenant-owned table has `tenant_id` and a row-level security policy from the migration that creates it; tests/api/test_rls.py
fails if one does not.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, Float, Index, Integer, LargeBinary, SmallInteger, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.alerts import MAIL_AUDIENCES, MAIL_EVENTS, MAIL_STATUSES
from app.monitor.rules import (AUDIENCES, ENDPOINT_STATES, EXPECT, INSTANCE_STATES, KINDS, REASONS, SEVERITIES, SUBJECT_TYPES,
                               WHOSE)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


# ---- the directory copy (written by the sync only) ----

class Tenant(Base):
    """An organization entitled to PhotonVox. `id` is the directory's organization id, the same in every product."""
    __tablename__ = "tenant"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    # Its address in every Photon product, /org/<slug>/ (the directory's; the suite's URL convention), and the ones it had, which redirect.
    slug: Mapped[Optional[str]] = mapped_column(String(63))
    former_slugs: Mapped[List[str]] = mapped_column(JSONB, default=list)
    partner_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    plan_key: Mapped[str] = mapped_column(String(60), default="")
    # active | suspended | removed. "removed" = no longer entitled to PhotonVox: the row stays, access ends.
    status: Mapped[str] = mapped_column(String(20), default="active")
    # Where the organization's data lives (suite §5); PhotonVox places new phone systems on an instance in this region (ARCHITECTURE §5).
    home_region: Mapped[str] = mapped_column(String(40), default="us-east")
    # The keys of every product the organization has switched on (the directory's `products`, sorted).
    products: Mapped[List[str]] = mapped_column(JSONB, default=list)
    # The suite's demo organization (the directory's `demo`): placed on a simulated engine only, and left out of usage, billing and alerts.
    demo: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__ = (CheckConstraint("status in ('active', 'suspended', 'removed')", name="ck_tenant_status"),)


class Site(Base):
    __tablename__ = "site"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True)   # unique across the suite, never changes
    name: Mapped[str] = mapped_column(String(200))
    address: Mapped[str] = mapped_column(Text, default="")
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    latitude: Mapped[Optional[float]] = mapped_column(Float)
    longitude: Mapped[Optional[float]] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default="active")
    __table_args__ = (CheckConstraint("status in ('active', 'removed')", name="ck_site_status"),)


class Person(Base):
    """One per PhotonID account: `sub` is the OIDC subject. A person invited but not yet signed in may have none."""
    __tablename__ = "person"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    sub: Mapped[Optional[str]] = mapped_column(String(200), unique=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    email: Mapped[str] = mapped_column(String(320), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # From the directory's person document (directory/projection.py `staff_flags`), never set here: the directory's platform administrators,
    # and Photon staff = those administrators and every member, in any role, of partner Photon. `is_staff` is what the platform pages check.
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_staff: Mapped[bool] = mapped_column(Boolean, default=False)


class Access(Base):
    """A person's effective access in one organization, as the directory computed it."""
    __tablename__ = "access"
    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    role: Mapped[str] = mapped_column(String(20))
    scope_all: Mapped[bool] = mapped_column(Boolean, default=True)
    site_ids: Mapped[List[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list, server_default=text("'{}'"))
    source: Mapped[str] = mapped_column(String(10), default="direct")   # direct | partner
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # Lower-ranked entries that cover the rest: [{role, scope: {type, site_ids?}, source}] (the directory's `others`).
    others: Mapped[List[Dict[str, Any]]] = mapped_column(JSONB, default=list, server_default=text("'[]'"))
    __table_args__ = (
        CheckConstraint("role in ('owner', 'admin', 'user')", name="ck_access_role"),
        CheckConstraint("source in ('direct', 'partner')", name="ck_access_source"),
        CheckConstraint("scope_all or cardinality(site_ids) > 0", name="ck_access_scope"),
        Index("ix_access_tenant", "tenant_id"),
    )


class SyncState(Base):
    """One row: where we are in the directory's change feed."""
    __tablename__ = "sync_state"
    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, default=1)
    cursor: Mapped[int] = mapped_column(BigInteger, default=0)
    last_pull_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_ok_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    roles_published_hash: Mapped[str] = mapped_column(String(64), default="")
    __table_args__ = (CheckConstraint("id = 1", name="ck_sync_state_single"),)


# ---- PhotonVox's own ----

class AuditLog(Base):
    """Append-only: the app and system roles can add and read rows, never change or delete them. Details never hold secrets."""
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    tenant_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    actor_person_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    actor_label: Mapped[str] = mapped_column(String(320), default="")
    # How the actor came to have the access they used: direct | partner | platform. Customers see partner staff's actions as "Partner support".
    actor_source: Mapped[str] = mapped_column(String(10), default="direct")
    action: Mapped[str] = mapped_column(String(60))
    target_type: Mapped[str] = mapped_column(String(40), default="")
    target_id: Mapped[str] = mapped_column(String(80), default="")
    detail: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)
    # No INSERT ... RETURNING: Postgres allows it only for rows the inserter may also read, and the people who write the log (admins) are not the
    # people who read it (owners).
    __table_args__ = (Index("ix_audit_tenant_at", "tenant_id", "at"), {"implicit_returning": False})


class PbxInstance(Base):
    """A FusionPBX engine PhotonVox publishes to (ARCHITECTURE §5). Platform-wide: Photon staff see and change it; nothing here is a customer's.
    Its database login and agent secret are sealed (app/crypto.py)."""
    __tablename__ = "pbx_instance"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    region: Mapped[str] = mapped_column(String(40), default="us-east")
    role: Mapped[str] = mapped_column(String(20), default="active")          # active | standby | draining
    hostname: Mapped[str] = mapped_column(String(120))                       # FreeSWITCH's own hostname (part of a cache key)
    database_url_sealed: Mapped[str] = mapped_column(Text, default="")
    agent: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)      # how to reach its vox-agent: {"kind": "http", "url": ...}
    agent_secret_sealed: Mapped[str] = mapped_column(Text, default="")
    # [{key, proxy, addresses}] and, per call class, the upstream keys in Photon's order ({"national": ["htc"], ...}); 911's upstream.
    upstreams: Mapped[List[Dict[str, Any]]] = mapped_column(JSONB, default=list)
    routing: Mapped[Dict[str, List[str]]] = mapped_column(JSONB, default=dict)
    emergency_upstream: Mapped[str] = mapped_column(String(60), default="")
    versions: Mapped[Dict[str, str]] = mapped_column(JSONB, default=dict)   # FusionPBX, FreeSWITCH, as last reported
    # The engine's own, hand-built gateways by key -> gateway id (the live engine, decision 32): routing may name them; PhotonVox never writes them.
    own_gateways: Mapped[Dict[str, str]] = mapped_column(JSONB, default=dict)
    # How each upstream wants North American numbers: "e164" (the default) or "nanp10" (ten digits; HTC as HUEPC's routes send it today).
    dial_formats: Mapped[Dict[str, str]] = mapped_column(JSONB, default=dict)
    # Outgoing mail (voicemail to email): {host, port, secure, username, from, from_name}; Postmark's SMTP with a voicemail server's token.
    email: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)
    # An engine whose phones and calls are simulated (staging, for the demo organization): it takes demo organizations only, and they nothing else.
    simulated: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    sip_access: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)  # devices' SIP: {"port", "transport", "outbound_proxy"}; empty = 5060/udp
    email_password_sealed: Mapped[str] = mapped_column(Text, default="")
    # Its vox-gateway, the PhotonVox app's way in (docs/A1-PLAN.md §8.1, decision 21): {"kind": "http", "admin_url": "http://…:8782",
    # "device_url": "wss://…:8443/v1/device"}, set by `manage set-gateway`; empty: the engine does not serve the app. Its secret sealed; its last
    # /v1/status with the time it was read.
    gateway: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)
    gateway_secret_sealed: Mapped[str] = mapped_column(Text, default="")
    gateway_status: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)
    # How the monitor reads the engine (docs/STEP5-PLAN.md §3.9; app/monitor/classify.py MonitorSettings), set by `manage set-monitor`:
    # {pinging_profiles, trunk_profiles, app_profiles, required_profiles, live_every_s}; empty: the defaults. Its own login on the engine
    # (photonvox_ro, `manage set-monitor-db`), sealed; empty: the normal login. Staff's maintenance window: partner email held until then.
    monitor: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)
    monitor_database_url_sealed: Mapped[str] = mapped_column(Text, default="")
    maintenance_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (CheckConstraint("role in ('active', 'standby', 'draining')", name="ck_pbx_instance_role"),)


class PhoneSystem(Base):
    """An organization's phone system (decision 4: one per organization): its working draft, where it runs and what is published."""
    __tablename__ = "phone_system"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), unique=True)
    instance_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    domain_name: Mapped[str] = mapped_column(String(200), unique=True)
    domain_uuid: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), unique=True)
    draft: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)      # the document being built (app/document/model.py)
    draft_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    published_version: Mapped[Optional[int]] = mapped_column(Integer)       # the version running on the engine, when one is
    # new: nothing published yet | publishing | ready | failed (the last publish failed; the previous version runs) | changed (edited outside)
    status: Mapped[str] = mapped_column(String(20), default="new")
    drift: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)      # the last drift check: {checked_at, changed: [...], missing: [...], extra: [...]}
    # A hand-built domain taken over in place (decision 32; app/engine/importer.py): {objects, rows, ids, meanings, extras: {"table:id": hash}}.
    # None for a phone system PhotonVox built itself.
    adoption: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)
    # A failed publish whose put-back failed too: {version, since, tries, next_at}, tried again by the worker (service.retry_put_backs). None:
    # nothing to put back.
    put_back: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB(none_as_null=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (CheckConstraint("status in ('new', 'publishing', 'ready', 'failed', 'changed')", name="ck_phone_system_status"),)


class PhoneSystemVersion(Base):
    """Every publish is a version (ARCHITECTURE §8): the document as published, who and when, and how its check went. Undo publishes an earlier
    version's document again, as a new version."""
    __tablename__ = "phone_system_version"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    number: Mapped[int] = mapped_column(Integer)
    document: Mapped[Dict[str, Any]] = mapped_column(JSONB)
    note: Mapped[str] = mapped_column(String(200), default="")               # "restored from version 3", "undo after a failed check"
    # queued -> publishing -> ready | failed (and then the previous ready version is restored) ; superseded once a later one is ready
    state: Mapped[str] = mapped_column(String(20), default="queued")
    check: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)      # the synthetic check: [{kind, number, expect, got, ok}]
    error: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    created_by_label: Mapped[str] = mapped_column(String(320), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # The carrier override this version was published under (provider, routing, emergency_gateway), or None: the instance's own routes. The drift check
    # and the put-back after a failed publish rebuild the RUNNING version from this, not from the override as it is now (it may not be published yet).
    carrier: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)
    __table_args__ = (UniqueConstraint("phone_system_id", "number", name="uq_phone_system_version_number"),
                      CheckConstraint("state in ('queued', 'publishing', 'ready', 'failed', 'superseded')", name="ck_phone_system_version_state"))


class EngineObject(Base):
    """What the running version wrote on its engine: one row per FusionPBX row, with the hash of PhotonVox's columns. The next publish removes
    what is no longer wanted; the drift check compares against it."""
    __tablename__ = "engine_object"
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    table_name: Mapped[str] = mapped_column(String(60), primary_key=True)
    object_uuid: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    hash: Mapped[str] = mapped_column(String(64))
    # The columns call handling manages on this row and the values written (docs/CALL-HANDLING-PLAN.md §5): so a setting that is cleared puts back
    # what it changed, and only where the engine still holds what was written. None for every row that exists today.
    managed: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)


class EngineSecret(Base):
    """The SIP passwords and voicemail PINs PhotonVox's adapter gave a phone system's rows, sealed. Only the system reads them (to provision
    phones through GDMS and to email a user their PIN); no policy lets the API's role see this table."""
    __tablename__ = "engine_secret"
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    label: Mapped[str] = mapped_column(String(80), primary_key=True)         # "extension:101", "voicemail:101"
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    sealed: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EmergencyLocation(Base):
    """A site's emergency (911) address (ARCHITECTURE §11). A site gets no phones until one is validated. R1 validates by hand: an admin enters
    it, Photon staff check it and register it with the upstream (a staff queue), until HTC's process is known (BUILD-GUIDE GATE 3b)."""
    __tablename__ = "emergency_location"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    key: Mapped[str] = mapped_column(String(40))                             # what the document's sites refer to ("main", "floor-2")
    address: Mapped[Dict[str, Any]] = mapped_column(JSONB)                   # {street, unit, city, state, zip}
    status: Mapped[str] = mapped_column(String(20), default="pending")       # pending | validated | rejected
    note: Mapped[str] = mapped_column(Text, default="")
    validated_by_label: Mapped[str] = mapped_column(String(320), default="")
    validated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("site_id", "key", name="uq_emergency_location_site_key"),
                      CheckConstraint("status in ('pending', 'validated', 'rejected')", name="ck_emergency_location_status"))


class EmergencyNumber(Base):
    """The 911 address each number the organization holds is registered at with its carrier (Connor, 2026-11-13: Hickory keeps this by hand
    per DID). PhotonVox holds the truth; a change makes a carrier request; the number is shown unconfirmed until the carrier confirms."""
    __tablename__ = "emergency_number"
    number: Mapped[str] = mapped_column(String(16), primary_key=True)              # E.164
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    location_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))   # None: the number is being removed from the carrier's records
    carrier: Mapped[str] = mapped_column(String(40), default="htc")
    status: Mapped[str] = mapped_column(String(20), default="unconfirmed")         # unconfirmed | requested | confirmed
    request_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))    # the open request that will confirm it
    confirmed_location_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))   # what the carrier last confirmed
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__ = (CheckConstraint("status in ('unconfirmed', 'requested', 'confirmed')", name="ck_emergency_number_status"),)


class CarrierRequest(Base):
    """A request to a carrier to add, change or remove numbers' 911 addresses, tracked until it confirms. Hickory: an email (or a ticket) that
    Photon staff mark confirmed when Hickory answers; a carrier with an API later submits and polls through the same record."""
    __tablename__ = "carrier_request"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    carrier: Mapped[str] = mapped_column(String(40), default="htc")
    method: Mapped[str] = mapped_column(String(20), default="email")               # email | ticket | api
    items: Mapped[List[Dict[str, Any]]] = mapped_column(JSONB)                     # [{number, action: add|change|remove, address}]
    status: Mapped[str] = mapped_column(String(20), default="open")                # open (to send) | sent | confirmed | rejected | superseded
    reference: Mapped[str] = mapped_column(String(200), default="")                # the email's message id, the ticket number, the API's id
    note: Mapped[str] = mapped_column(Text, default="")
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    closed_by_label: Mapped[str] = mapped_column(String(320), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (CheckConstraint("status in ('open', 'sent', 'confirmed', 'rejected', 'superseded')", name="ck_carrier_request_status"),
                      CheckConstraint("method in ('email', 'ticket', 'api')", name="ck_carrier_request_method"))


class SpeechAudio(Base):
    """Greetings already spoken (decision 30), by a hash of voice and text: the same words in the same voice are paid for once, and a phone
    system moved to another engine takes its audio with it. The system's own (the worker publishes)."""
    __tablename__ = "speech_audio"
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    voice: Mapped[str] = mapped_column(String(60))
    characters: Mapped[int] = mapped_column(Integer)
    audio: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class HeldNumber(Base):
    """The numbers Photon holds (from its carriers) and which organization each is assigned to; a phone system may use only its own (security
    review C2: without this a document could claim another organization's number, caller ID or 911 call-back number). Staff assign them."""
    __tablename__ = "held_number"
    number: Mapped[str] = mapped_column(String(16), primary_key=True)                # E.164
    tenant_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), index=True)   # None: Photon's stock
    carrier: Mapped[str] = mapped_column(String(40), default="htc")
    note: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # A carrier with an API (Telnyx, migration 0024). The rows of HTC numbers keep the defaults: active, no 911 state of PhotonVox's own.
    provider_ref: Mapped[str] = mapped_column(String(40), default="")                 # Telnyx's phone_number id
    provider_order_ref: Mapped[str] = mapped_column(String(40), default="")           # Telnyx's number_orders id
    state: Mapped[str] = mapped_column(String(12), default="active")                  # ordering | active | failed | releasing | porting (still with the old provider: docs/PORTING.md)
    state_detail: Mapped[str] = mapped_column(String(300), default="")
    monthly_cents: Mapped[Optional[int]] = mapped_column(Integer)
    upfront_cents: Mapped[Optional[int]] = mapped_column(Integer)
    ordered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ordered_by_label: Mapped[str] = mapped_column(String(320), default="")
    e911_status: Mapped[str] = mapped_column(String(14), default="none")              # none | provisioning | registered | failed
    e911_address_ref: Mapped[str] = mapped_column(String(40), default="")             # the carrier's address record
    e911_location_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))  # the EmergencyLocation it was registered from
    e911_address_hash: Mapped[str] = mapped_column(String(64), default="")            # of the address registered: "stale" is computed from it
    e911_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))      # when `registered` was last confirmed by a read-back
    e911_detail: Mapped[str] = mapped_column(String(300), default="")
    checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))   # when the worker or staff last read it back from the carrier
    __table_args__ = (CheckConstraint("state in ('ordering', 'active', 'failed', 'releasing', 'porting')", name="ck_held_number_state"),
                      CheckConstraint("e911_status in ('none', 'provisioning', 'registered', 'failed')", name="ck_held_number_e911_status"),
                      CheckConstraint("e911_status = 'none' OR provider_ref <> ''", name="ck_held_number_e911_provider"))


class CarrierConnection(Base):
    """Photon's account with a carrier that has an API (Telnyx), one row per provider. Platform-wide and the system's own: the API's role has no
    privilege on it, so the sealed key can be read only by the system (the staff routes and the worker open a system session for it). The key
    is never returned, logged or audited; `last_error` is a plain sentence, never a response body."""
    __tablename__ = "carrier_connection"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(20), unique=True)
    api_key_sealed: Mapped[str] = mapped_column(Text)
    gateway_key: Mapped[str] = mapped_column(String(40), default="telnyx")      # the key the engine's own gateway has in pbx_instance.own_gateways
    connection_id: Mapped[str] = mapped_column(String(40))                      # the carrier's IP connection
    connection_name: Mapped[str] = mapped_column(String(80), default="")
    profile_id: Mapped[str] = mapped_column(String(40))                         # its outbound voice profile
    profile_name: Mapped[str] = mapped_column(String(80), default="")
    engine_address: Mapped[str] = mapped_column(String(64), default="")         # informational: PhotonVox never writes it to the carrier
    engine_port: Mapped[int] = mapped_column(Integer, default=5080)
    last_balance: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)   # as the carrier sends it (strings)
    last_ok_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__ = (CheckConstraint("provider in ('telnyx')", name="ck_carrier_connection_provider"),)


class PhoneSystemCarrier(Base):
    """An organization's phone system uses a carrier other than its instance's own routing (Telnyx): which gateways carry each call class and 911. Its own
    table, read-only for the API's role, so a customer-facing bug can never write it. Without a row the phone system follows its instance. Keyed by the
    ORGANIZATION (not the phone system row), so the setting survives removing the phone system and building it again."""
    __tablename__ = "phone_system_carrier"
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    provider: Mapped[str] = mapped_column(String(20))
    routing: Mapped[Dict[str, List[str]]] = mapped_column(JSONB)                # {"national": ["telnyx"], "toll_free": [...], "service": [...]}
    emergency_gateway: Mapped[str] = mapped_column(String(60))
    note: Mapped[str] = mapped_column(String(200), default="")
    set_by_label: Mapped[str] = mapped_column(String(320), default="")
    set_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (CheckConstraint("provider in ('telnyx')", name="ck_phone_system_carrier_provider"),)


class IntegrationToken(Base):
    """A per-organization token another Photon product uses to read PhotonVox (scope `vox:entry`: PhotonEntry's door stations, with their SIP
    passwords, and who answered a door's call). Made by the organization's admins, shown once, kept only as a SHA-256 hash, revocable, and with an end
    date (none on the ones made before migration 0030)."""
    __tablename__ = "integration_token"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    scope: Mapped[str] = mapped_column(String(40))
    label: Mapped[str] = mapped_column(String(100), default="")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    hint: Mapped[str] = mapped_column(String(8), default="")              # the token's last four characters, to tell tokens apart
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    staff_told: Mapped[str] = mapped_column(String(20), default="", server_default="")    # what the daily summary last said of it (token_age.stage)


# ---- the PhotonVox app (docs/A1-PLAN.md §7, §8.1; migration 0011) ----

class PhoneUserLink(Base):
    """Which PhotonID person a phone user (the document's user) is: set by an admin, never guessed from an email (D7). One person per phone
    user; a person may have several. Only a person with a direct access row in the organization is linked. It sits outside the document, so
    an undo never links anyone again."""
    __tablename__ = "phone_user_link"
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_key: Mapped[str] = mapped_column(String(40), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    linked_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    linked_by_label: Mapped[str] = mapped_column(String(320), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


REVOKED_REASONS = ("signed_out", "revoked", "user_removed", "person_removed", "access_removed", "link_removed", "org_removed", "idle")


class AppDevice(Base):
    """A device that calls as a phone user through the engine's vox-gateway: a browser, and later the desktop and phone apps. It holds its own
    P-256 key and never a SIP password (decision 21). Bound to (phone system, user key), never to the extension (D6). Enrolled by its person
    with PhotonID, or paired with an admin's code (no person). Revoked devices stay: the gateway tells their holders to wipe (§6.4)."""
    __tablename__ = "app_device"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    user_key: Mapped[str] = mapped_column(String(40))
    site_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))     # the user's site, refreshed at each publish
    person_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), index=True)   # None: paired
    enrolled_via: Mapped[str] = mapped_column(String(10))                        # photonid | pairing
    pairing_code_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    public_key: Mapped[str] = mapped_column(Text)                                 # SPKI DER, base64url (the 91-byte uncompressed P-256 form)
    key_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    key_alg: Mapped[str] = mapped_column(String(10), default="ES256")
    platform: Mapped[str] = mapped_column(String(10))                            # browser | desktop | ios | android
    model: Mapped[str] = mapped_column(String(80), default="")
    app_version: Mapped[str] = mapped_column(String(40), default="")
    label: Mapped[str] = mapped_column(String(80), default="")
    wake: Mapped[str] = mapped_column(String(10), default="none")                # none | fcm (A3, migration 0023)
    push_token_sealed: Mapped[str] = mapped_column(Text, default="")            # the FCM registration token, sealed (crypto.seal); '' for none
    push_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))   # when the token was last set
    push_proof_t: Mapped[int] = mapped_column(BigInteger, default=0)            # the newest push proof's t (unix s): only a later t is accepted
    # The token's SHA-256, to find the other devices that hold it; '' for none, or for one set before migration 0028 (worked out when it is needed).
    push_token_sha256: Mapped[str] = mapped_column(String(64), default="", server_default="")
    unwakeable_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))     # since when the gateway cannot wake it (its sweep)
    # What the phone last said keeps it from ringing (its own report; [] when nothing does), and when; None: it has never said.
    ring_problems: Mapped[List[str]] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    ring_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[str] = mapped_column(String(20), default="")          # '' while active, else one of REVOKED_REASONS
    revoked_by_label: Mapped[str] = mapped_column(String(120), default="")
    __table_args__ = (
        CheckConstraint("platform in ('browser', 'desktop', 'ios', 'android')", name="ck_app_device_platform"),
        CheckConstraint("enrolled_via in ('photonid', 'pairing')", name="ck_app_device_enrolled_via"),
        CheckConstraint("wake in ('none', 'fcm')", name="ck_app_device_wake"),
        CheckConstraint("revoked_reason in (" + ", ".join(f"'{r}'" for r in ("",) + REVOKED_REASONS) + ")", name="ck_app_device_revoked_reason"),
        CheckConstraint("(enrolled_via = 'photonid' AND person_id IS NOT NULL AND pairing_code_id IS NULL) OR "
                        "(enrolled_via = 'pairing' AND person_id IS NULL AND pairing_code_id IS NOT NULL)", name="ck_app_device_how"),
        CheckConstraint("(revoked_at IS NULL) = (revoked_reason = '')", name="ck_app_device_revoked"),
        Index("ix_app_device_line", "phone_system_id", "user_key"),
    )


class AppDeviceEvent(Base):
    """What a device told about 911 (POST /devices/v1/self/report, or the notice confirmed with an enrollment): `emergency_notice`, the 911 notice its
    person confirmed ({version}: the record that is kept), and `emergency_dial`, 911 dialed in the app ({number, route, reason, outcome, fallback};
    never digits, never a location). Once per (device, event id). It says whose device it was, so it means something once the device is gone. The
    system's own: no policy lets the API's role see it."""
    __tablename__ = "app_device_event"
    device_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    person_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))        # None: paired with an admin's code
    user_key: Mapped[str] = mapped_column(String(40))
    platform: Mapped[str] = mapped_column(String(10))
    app_version: Mapped[str] = mapped_column(String(40), default="", server_default="")
    type: Mapped[str] = mapped_column(String(40))
    data: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))                       # the device's clock, never later than ours
    # On `emergency_notice`: when the person was first found without the line (app/retention.py mark_lines), None while they have it.
    line_ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class PairingCode(Base):
    """A code an admin makes for one phone user, for a device to pair with (QR, decision 25; A1-PLAN §7.3): 15 minutes, used once, kept only as
    an HMAC under SECRETS_KEY (photonguard's enroll.py), with its first two characters as a hint (app/devices.py HINT_CHARS)."""
    __tablename__ = "pairing_code"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    user_key: Mapped[str] = mapped_column(String(40))
    code_mac: Mapped[str] = mapped_column(String(64), unique=True)
    hint: Mapped[str] = mapped_column(String(2), default="")
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    created_by_label: Mapped[str] = mapped_column(String(320), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    used_by_device_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    canceled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class GatewayPush(Base):
    """What a phone system's gateway was last sent (D3; A1-PLAN §8.4, P3): the revision due, the one pushed and its content hash, and the last
    failure in a plain sentence. The system's own: no policy lets the API's role see it."""
    __tablename__ = "gateway_push"
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    instance_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    revision: Mapped[int] = mapped_column(BigInteger, default=0)
    pushed_revision: Mapped[int] = mapped_column(BigInteger, default=0)
    pushed_hash: Mapped[str] = mapped_column(String(64), default="")
    pushed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    error: Mapped[str] = mapped_column(String(300), default="")
    error_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


# ---- Step 4: Grandstream GDMS and phones (migration 0017; docs/GDMS.md, ARCHITECTURE §12, §13) ----

class GdmsConnection(Base):
    """Photon's GDMS account for one environment (decision 11: one GDMS organization per environment). Platform-wide and the system's own: the
    API's role has no policy on it. The client secret and the password's hash (sha256(md5(password)), what the token call sends; the password
    itself is never kept) are sealed; the push receiver's token is kept as its SHA-256 only."""
    __tablename__ = "gdms_connection"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(40), unique=True, default="default")
    host: Mapped[str] = mapped_column(String(120))
    api_version: Mapped[str] = mapped_column(String(10), default="v1.0.0")
    client_id: Mapped[str] = mapped_column(String(120))
    client_secret_sealed: Mapped[str] = mapped_column(Text)
    username: Mapped[str] = mapped_column(String(200))
    password_hash_sealed: Mapped[str] = mapped_column(Text)
    org_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    root_site_id: Mapped[Optional[int]] = mapped_column(BigInteger)     # the GDMS site PhotonVox nests its customers under (None: top level)
    notify_token_hash: Mapped[str] = mapped_column(String(64), default="")
    last_ok_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GdmsSite(Base):
    """A GDMS site PhotonVox made: the customer's own node (`site_id` None) and one per directory site under it (decision 11's tree)."""
    __tablename__ = "gdms_site"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    site_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    gdms_site_id: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GdmsSipServer(Base):
    """The phone system's SIP server in GDMS (server = its SIP domain; one per phone system)."""
    __tablename__ = "gdms_sip_server"
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    gdms_server_id: Mapped[int] = mapped_column(BigInteger)
    server: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GdmsSipAccount(Base):
    """An extension's SIP account in GDMS. `secret_hash` is a keyed hash (HMAC-SHA256, app.crypto.mac; the first version of this table held a
    plain SHA-256, which is still recognized) of the password GDMS was last given, so a rotated password is noticed and sent again; the password itself
    is only in engine_secret (sealed)."""
    __tablename__ = "gdms_sip_account"
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    extension: Mapped[str] = mapped_column(String(10), primary_key=True)
    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    gdms_account_id: Mapped[int] = mapped_column(BigInteger)
    secret_hash: Mapped[str] = mapped_column(String(64), default="")
    display_name: Mapped[str] = mapped_column(String(100), default="")
    # created: PhotonVox made it (an enrollment, or a rotation that took it over), so it may change and, for a user an enrollment added, delete
    # it. existing: it was in GDMS before PhotonVox met it (HUEPC's, copied by hand with the engine's password): reused as it is, never edited
    # or deleted by an enrollment; `secret_hash` is then empty (GDMS never says a password, and the engine's is not read to record one).
    origin: Mapped[str] = mapped_column(String(10), default="created", server_default="created")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class PasswordRotation(Base):
    """One controlled change of an extension's SIP password, taking over a hand-built extension (docs/ENGINE.md, "Hickory fully managed"; the
    operator's `gdms manage-phones`). The passwords are sealed here, nowhere else readable: `old_sealed` so an undo can put the old one back, and
    until `--finalize` forgets it; `new_sealed` is also the extension's `engine_secret` once the rotation is done. The system's own: the API's
    role has no policy on it. At most one live rotation (applying or done) per extension; a restored or finalized one stays as the record."""
    __tablename__ = "password_rotation"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    extension: Mapped[str] = mapped_column(String(10))
    # takeover: the operator's controlled change of a hand-built extension's password (phones/convert.py, with an undo); removal: the new password of an
    # extension whose phone was removed (phones/retire.py: no phone to wait for, no put back). One live rotation per extension, whichever it is for.
    purpose: Mapped[str] = mapped_column(String(10), default="takeover", server_default="takeover")
    # applying (a step is under way, or stopped part way: `--apply` again resumes or `--undo` restores) | done (verified: the phone is back on
    # the new password) | restored (the old password is back, everywhere) | forgotten (done, and the old password discarded: `--finalize`)
    state: Mapped[str] = mapped_column(String(20), default="applying")
    steps: Mapped[List[str]] = mapped_column(JSONB, default=list)
    old_sealed: Mapped[str] = mapped_column(Text, default="")
    new_sealed: Mapped[str] = mapped_column(Text, default="")
    gdms_account_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    phones: Mapped[List[str]] = mapped_column(JSONB, default=list)        # the MACs of the phones this rotation took off "adopted" (an undo puts them back)
    error: Mapped[str] = mapped_column(Text, default="")
    operator: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__ = (CheckConstraint("state in ('applying', 'done', 'restored', 'forgotten')", name="ck_password_rotation_state"),
                      Index("uq_password_rotation_live", "phone_system_id", "extension", unique=True,
                            postgresql_where=text("state in ('applying', 'done')")))


class Phone(Base):
    """A desk phone (ARCHITECTURE §6, §13): known by its MAC, at a site (its 911 location is the site's), on a user's extension or none yet.
    `gdms` holds what GDMS last said (status, account status, model, firmware, public address); `registered` what the engine last said.
    A MAC is held by one live phone at a time (a partial unique index: removed phones keep their row)."""
    __tablename__ = "phone"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    mac: Mapped[str] = mapped_column(String(12))                 # 12 upper-case hex digits, no separators
    serial: Mapped[str] = mapped_column(String(40))              # '' only for a Yealink phone whose serial was not given
    # Who manages its settings: grandstream (GDMS) or yealink (PhotonVox's own files: docs/YEALINK.md, app/phones/provider.py).
    vendor: Mapped[str] = mapped_column(String(20), default="grandstream", server_default="grandstream")
    model: Mapped[str] = mapped_column(String(40), default="")
    user_key: Mapped[Optional[str]] = mapped_column(String(40))
    extension: Mapped[Optional[str]] = mapped_column(String(10))
    # enrolling -> ready | failed ; ready -> removing -> removed (or back to ready when the removal fails)
    state: Mapped[str] = mapped_column(String(20), default="enrolling")
    # Found in GDMS as it was (`gdms adopt`: HUEPC's phones, moved into Photon's GDMS organization by hand). PhotonVox only reads them: it
    # never removes, re-provisions or changes one, and no enrollment step runs for it.
    adopted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Taken over by the operator's `gdms manage-phones --apply` (app/phones/convert.py): the phone was adopted, and PhotonVox then took over its extension's SIP
    # password in a verified rotation, so it is no longer adopted and is treated like a phone PhotonVox enrolled (a removal resets it and re-keys the extension).
    # Set only by that conversion, in the same transaction that clears `adopted`; cleared only by its `--undo`. NULL for every other phone, a phone converted before
    # this column existed included (nothing sets it implicitly: such a phone stays "not enrolled", as it was).
    converted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # The enrollment that added this phone also added its user (a new user: the extension, its voicemail and its GDMS account). Removing the
    # phone may then remove them too (`with_user`), and only then: a user that was there before, or that someone else's phone also uses, never.
    created_user: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # The person who added it confirmed the phone will sit at its site's validated 911 address (the add screen asks; recorded for the audit).
    location_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    gdms: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)
    # A Yealink phone: what may be shown of its settings files ({first_at, last_at, firmware, rps, rps_words}); {} for a Grandstream phone.
    provision: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    gdms_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    status_due_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))   # a GDMS push notice asked for a fresh look
    online_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))       # first seen online in GDMS
    registered: Mapped[Optional[bool]] = mapped_column(Boolean)
    registered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))   # first seen registered on the engine
    error_code: Mapped[str] = mapped_column(String(40), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    created_by_label: Mapped[str] = mapped_column(String(320), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    removed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # A paging speaker's allow list (GSC35xx; app/phones/paging.py, docs/GDMS.md "Paging speakers"): the numbers whose calls it answers by itself, `[{number, name}]`.
    # PhotonVox keeps the list whole and sends it whole (it replaces the speaker's own). `paging_push_state`: '' never sent, 'pushed' GDMS accepted the last send,
    # 'failed' it did not (the list is kept; `paging_push_detail` says why, in a sentence). Empty for every other phone.
    paging_allow: Mapped[List[Dict[str, str]]] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    paging_pushed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    paging_push_state: Mapped[str] = mapped_column(String(12), default="", server_default="")
    paging_push_detail: Mapped[str] = mapped_column(String(300), default="", server_default="")
    __table_args__ = (CheckConstraint("state in ('enrolling', 'ready', 'failed', 'removing', 'removed')", name="ck_phone_state"),
                      CheckConstraint("mac ~ '^[0-9A-F]{12}$'", name="ck_phone_mac"),
                      CheckConstraint("vendor in ('grandstream', 'yealink')", name="ck_phone_vendor"),
                      Index("uq_phone_live_mac", "mac", unique=True, postgresql_where=text("state <> 'removed'")))


class Enrollment(Base):
    """The steps of adding (or removing) one phone, each recorded when done, so a retry continues where it stopped (ARCHITECTURE §13 step 4).
    `wait_version`: a new user's extension is published first; the steps start once that version is ready."""
    __tablename__ = "enrollment"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    phone_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    kind: Mapped[str] = mapped_column(String(10), default="add")              # add | remove
    state: Mapped[str] = mapped_column(String(20), default="queued")          # queued | done | failed
    steps: Mapped[List[str]] = mapped_column(JSONB, default=list)
    wait_version: Mapped[Optional[int]] = mapped_column(Integer)
    # A removal that also removes the user the phone's enrollment added (their extension, voicemail and GDMS account): Phone.created_user.
    with_user: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Who asked for a removal (the route's person, or the operator's command): the removal's publish and audit records are theirs, not the phone's adder's.
    requested_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    requested_by_label: Mapped[str] = mapped_column(String(320), default="", server_default="")
    # A removal's outcome, kept as it happens (app/phones/retire.py): `reset` {code, why, task_id, ...} and `credential` {code, others}; and the operator's own
    # options for it (`no_reset`, `reset_wait_s`: only `gdms remove-phone` sets them, never a route). No password, ever.
    result: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_try_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    error_code: Mapped[str] = mapped_column(String(40), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__ = (CheckConstraint("kind in ('add', 'remove')", name="ck_enrollment_kind"),
                      CheckConstraint("state in ('queued', 'done', 'failed')", name="ck_enrollment_state"))


# ---- Yealink phones (docs/YEALINK.md; migration 0033) ----
# All three hold secrets: the system's own, the API's role has no policy on them.

class YealinkConnection(Base):
    """Photon's account at Yealink (their management cloud's API, used for the redirect service only), and per firmware family the version staff chose
    ({"66": {"version", "url"}}). No row, or an empty host: phones still get their files, only the redirect service is not told."""
    __tablename__ = "yealink_connection"
    name: Mapped[str] = mapped_column(String(40), primary_key=True, default="default")
    host: Mapped[str] = mapped_column(String(120), default="", server_default="")
    client_id: Mapped[str] = mapped_column(String(200), default="", server_default="")
    client_secret_sealed: Mapped[str] = mapped_column(Text, default="", server_default="")
    firmware: Mapped[Dict[str, Dict[str, str]]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    last_ok_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class YealinkDevice(Base):
    """One Yealink phone's own address on PhotonVox's file server and the user name and password it shows there (app/yealink/access.py), and its web page's
    admin password. The address is found by its SHA-256; it, and both passwords, are sealed, because the
    phone is told them again in every file. `closed_at`: a removal closed it, and from then on it never answers a password again."""
    __tablename__ = "yealink_device"
    phone_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    token_sealed: Mapped[str] = mapped_column(Text)
    username: Mapped[str] = mapped_column(String(32))
    password_sealed: Mapped[str] = mapped_column(Text)
    admin_password_sealed: Mapped[str] = mapped_column(Text)
    first_fetch_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))      # the phone fetched its settings from its own address
    last_fetch_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_address: Mapped[str] = mapped_column(String(64), default="", server_default="")     # where from; never shown to a customer
    refused_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))          # the last refusal that was put in the audit log
    handed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))           # it was told its own address through a site's move address
    handed_address: Mapped[str] = mapped_column(String(64), default="", server_default="")
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cleared_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))          # the removed phone fetched the file that clears it
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class YealinkMove(Base):
    """One address for a whole site's phones, for the previous provider to put into them: open for a few days, one open per site. All it ever gives a
    phone is that phone's own address and credentials, once, and only for a phone that was added at that site (app/yealink/access.py)."""
    __tablename__ = "yealink_move"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)         # shown once, when it is opened: only the hashes are kept
    username: Mapped[str] = mapped_column(String(32))
    password_hash: Mapped[str] = mapped_column(String(64))
    # The site's internet addresses, as networks: only a request from there is answered. The person who opens it names them; else the first phone told here does.
    networks: Mapped[List[str]] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    created_by_label: Mapped[str] = mapped_column(String(320), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---- the buttons on desk phones (docs/PHONE-BUTTONS.md; migration 0034) ----

class ButtonLayout(Base):
    """One saved version of one layout of phone buttons (app/buttons/model.py): everybody's (`org`), a site's, a phone model's or a person's (`ref`: the site's id, the
    model, the user's key). A version is never changed; the one with the highest number counts. A place that is not in `buttons` is the same as in the layouts above."""
    __tablename__ = "button_layout"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    scope: Mapped[str] = mapped_column(String(10))
    ref: Mapped[str] = mapped_column(String(60), default="", server_default="")
    number: Mapped[int] = mapped_column(Integer)
    buttons: Mapped[Dict[str, Any]] = mapped_column(JSONB)
    note: Mapped[str] = mapped_column(String(200), default="", server_default="")
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    created_by_label: Mapped[str] = mapped_column(String(320), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (CheckConstraint("scope in ('org', 'site', 'model', 'person')", name="ck_button_layout_scope"),
                      CheckConstraint("(scope = 'org') = (ref = '')", name="ck_button_layout_ref"),
                      Index("uq_button_layout_version", "phone_system_id", "scope", "ref", "number", unique=True))


class ButtonSetting(Base):
    """An organization's two choices about buttons. No row: people don't change their own, and everybody may be watched."""
    __tablename__ = "button_setting"
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    own_buttons: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")          # a person may change the buttons of their own phone
    private_people: Mapped[List[str]] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))      # the users whose status is on nobody's button
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PhoneButtons(Base):
    """The buttons somebody put on one phone (app/buttons/service.py): exactly what they confirmed for it (`keys`, worked out), how it is getting there, and what the phone
    last had from here (`on_phone`, null until its maker's service said so once). No row: PhotonVox never sent this phone a button and doesn't know what is on it.
      waiting   confirmed, not sent yet (`why`: offline, on_call, service)
      sent      handed over; the phone hasn't been seen to have it (`why` not_confirmed: and nobody asks any more)
      done      the phone has it
      failed    it didn't work (`detail`)
      stopped   somebody took it back before it was sent"""
    __tablename__ = "phone_buttons"
    phone_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    keys: Mapped[List[Dict[str, Any]]] = mapped_column(JSONB)
    digest: Mapped[str] = mapped_column(String(64))
    replaced_unknown: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")     # confirmed though PhotonVox didn't know what was on it
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    approved_by_label: Mapped[str] = mapped_column(String(320), default="", server_default="")
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    state: Mapped[str] = mapped_column(String(10), default="waiting", server_default="waiting")
    why: Mapped[str] = mapped_column(String(20), default="", server_default="")
    detail: Mapped[str] = mapped_column(String(300), default="", server_default="")
    tries: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_try_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)       # null: nobody looks at it by itself any more
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    seen_before: Mapped[str] = mapped_column(String(40), default="", server_default="")                # when the phone last took settings before ours, in the service's words
    modules: Mapped[int] = mapped_column(Integer, default=0, server_default="0")                       # the highest side module ever sent to it: emptied when nothing is on it any more
    on_phone: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSONB(none_as_null=True))
    on_phone_digest: Mapped[str] = mapped_column(String(64), default="", server_default="")
    done_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    __table_args__ = (CheckConstraint("state in ('waiting', 'sent', 'done', 'failed', 'stopped')", name="ck_phone_buttons_state"),)


# ---- monitoring (docs/STEP5-PLAN.md §3.9; migration 0015) ----
# The monitor (app/monitor, WP5) writes these as the system; app/monitor/store.py turns the rules' dataclasses into their rows and back. The
# vocabularies are the rules' own, imported from rules.py (tests/api/test_monitor_models.py holds the migration's check constraints equal to
# them; tests/unit/test_monitor_timelines.py holds every cycle of every timeline to them).


def _one_of(column: str, values: Any, nullable: bool = False) -> str:
    listed = f"{column} in ({', '.join(repr(v) for v in values)})"
    return f"{column} is null or {listed}" if nullable else listed


class InstanceHealth(Base):
    """What the monitor last read of an engine (STEP5-PLAN §3.2): its state and what its vox-agent's `status` said. Photon staff's, as
    pbx_instance is. `rules_state` is what the rules carry to the next read beyond these columns (the whole InstanceState, every carrier
    gateway's GatewayState, each site's last state), so a restart of the monitor loses nothing."""
    __tablename__ = "instance_health"
    instance_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    state: Mapped[str] = mapped_column(String(20), default="unknown")       # ok | engine_down | blind | unknown
    state_since: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    agent_ok: Mapped[bool] = mapped_column(Boolean, default=False)           # its agent answered the latest `status` read
    error: Mapped[Optional[str]] = mapped_column(String(80))                 # the latest read's failure: a type name
    # As the latest well read said them (kept through a read that failed)
    agent_version: Mapped[Optional[str]] = mapped_column(String(20))
    operations: Mapped[Optional[List[str]]] = mapped_column(JSONB(none_as_null=True))   # the operations it allows; null from vox-agent 0.1.0
    freeswitch: Mapped[Optional[str]] = mapped_column(String(80))
    uptime_s: Mapped[Optional[int]] = mapped_column(BigInteger)
    calls: Mapped[Optional[int]] = mapped_column(Integer)
    registrations: Mapped[Optional[int]] = mapped_column(Integer)
    profiles: Mapped[List[Dict[str, Any]]] = mapped_column(JSONB, default=list)       # [{name, state}]
    gateways: Mapped[List[Dict[str, Any]]] = mapped_column(JSONB, default=list)       # [{profile, gateway, state, status, down, since}]
    rules_state: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)
    __table_args__ = (CheckConstraint(_one_of("state", INSTANCE_STATES), name="ck_instance_health_state"),)


class SystemStatus(Base):
    """What the monitor last read of one phone system: its `live` read (counts only: calls in progress, trunk channels, its carrier
    gateways' state; never a number or an address) and its usage figures. `rules_state`: its last good `live` read and the run of failed
    ones, which the rules carry to the next cycle."""
    __tablename__ = "system_status"
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    live_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))     # the latest `live` read, good or not
    live_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    live_error: Mapped[Optional[str]] = mapped_column(String(80))
    active_calls: Mapped[Optional[int]] = mapped_column(Integer)
    trunk_channels: Mapped[Optional[Dict[str, int]]] = mapped_column(JSONB(none_as_null=True))   # {trunk key: channels}; null: not known
    carrier: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB(none_as_null=True))          # {state, since}
    usage_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    usage_error: Mapped[Optional[str]] = mapped_column(String(80))
    # {timezone: {dayStart, monthStart, cdrCount7d, enabledExtensions, totalExtensions, concurrentCallsPeakMonth, extensions, trunks}}
    usage: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)
    rules_state: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)
    # The latest `live` read's registrations by extension, PhotonConsole's rule (0016; the feed's `extensions[].registered`, WP10):
    # {extension: {registered, fixed, soft, app}}; null when that read failed or before the first.
    registrations: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB(none_as_null=True))


class EndpointStatus(Base):
    """One endpoint (decision 5: each user's extension and each door station in the published document) as the monitor last judged it:
    one column per field of app/monitor/rules.py `Endpoint`. Its id is rules.endpoint_id(phone system, kind, doc key), which never changes;
    Step 4's phones reference it. `devices` never holds an address (classify.scrub)."""
    __tablename__ = "endpoint_status"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    site_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    kind: Mapped[str] = mapped_column(String(10))                            # user | door
    doc_key: Mapped[str] = mapped_column(String(40))
    extension: Mapped[str] = mapped_column(String(10))
    name: Mapped[str] = mapped_column(String(100), default="")
    state: Mapped[str] = mapped_column(String(20), default="never_seen")
    reason: Mapped[Optional[str]] = mapped_column(String(20))
    state_since: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    pending_state: Mapped[Optional[str]] = mapped_column(String(20))
    pending_since: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    pending_reads: Mapped[int] = mapped_column(Integer, default=0)
    remembered_state: Mapped[Optional[str]] = mapped_column(String(20))
    remembered_since: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    devices: Mapped[List[Dict[str, Any]]] = mapped_column(JSONB, default=list)        # [{class, vendor, model, firmware, profile, ping, ...}]
    app_devices: Mapped[List[Dict[str, Any]]] = mapped_column(JSONB, default=list)
    monitored: Mapped[bool] = mapped_column(Boolean, default=False)
    removed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    pinged: Mapped[Optional[bool]] = mapped_column(Boolean)
    expires_s: Mapped[Optional[int]] = mapped_column(Integer)
    companions: Mapped[List[str]] = mapped_column(JSONB, default=list)
    engine_drop: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__ = (
        UniqueConstraint("phone_system_id", "kind", "doc_key", name="uq_endpoint_status_doc"),
        CheckConstraint(_one_of("kind", ("user", "door")), name="ck_endpoint_status_kind"),
        CheckConstraint(_one_of("state", ENDPOINT_STATES), name="ck_endpoint_status_state"),
        CheckConstraint(_one_of("reason", REASONS, nullable=True), name="ck_endpoint_status_reason"),
        CheckConstraint(_one_of("pending_state", ("offline",), nullable=True), name="ck_endpoint_status_pending_state"),
        CheckConstraint(_one_of("remembered_state", ENDPOINT_STATES, nullable=True), name="ck_endpoint_status_remembered_state"),
    )


class EndpointSetting(Base):
    """An admin's expectation of one endpoint (decision 5): auto (monitored once a phone has been seen on it), yes (monitored from the start),
    no (not monitored). Kept apart from endpoint_status so the API never writes a row the monitor owns. Keyed by the phone system too, so a
    row made in one organization can never take another's endpoint id, and read only by both (app/monitor/store.py `expects_of`). The app
    role reaches a row only for an endpoint the monitor has listed at one of the person's sites (vx_my_endpoint, migration 0015)."""
    __tablename__ = "endpoint_setting"
    phone_system_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    endpoint_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    expect: Mapped[str] = mapped_column(String(4), default="auto")
    set_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    set_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (CheckConstraint(_one_of("expect", EXPECT), name="ck_endpoint_setting_expect"),)


class StatusEvent(Base):
    """A state change of an endpoint, a site, an instance or a gateway (never a repeat), kept EVENT_RETENTION_DAYS. Rows with no
    organization (an engine's, a gateway's) are staff's only."""
    __tablename__ = "status_event"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    tenant_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    site_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    subject_type: Mapped[str] = mapped_column(String(10))                    # endpoint | instance | gateway | site
    subject_id: Mapped[str] = mapped_column(String(200))
    from_state: Mapped[Optional[str]] = mapped_column(String(20))
    to_state: Mapped[str] = mapped_column(String(20))
    detail: Mapped[Optional[str]] = mapped_column(String(300))
    __table_args__ = (
        CheckConstraint(_one_of("subject_type", SUBJECT_TYPES), name="ck_status_event_subject_type"),
        Index("ix_status_event_subject", "subject_type", "subject_id", text("at DESC")),
        Index("ix_status_event_tenant_id", "tenant_id", "at"),
        Index("ix_status_event_at", "at"),
    )


class MonitorProblem(Base):
    """A problem the rules opened (§3.7), saying whose it is and who is told: one column per field of app/monitor/rules.py `Problem`
    (`since` is the trouble's own start, which can be earlier than `opened_at`). One open problem per kind and subject. Customer rows are the
    organization's admins' and owners' (by site where they have one); staff rows are Photon staff's only. Each column has one writer: the
    monitor the rules' (app/monitor/store.py PROBLEM_RULES), alerts (WP7) the notices as the system, the API the acknowledgement, while the
    problem is open, as the person (an acknowledgement always says who; withdrawn, all three are null)."""
    __tablename__ = "problem"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), index=True)   # None: a platform row
    site_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    instance_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    subject: Mapped[str] = mapped_column(String(200))                          # site:<id>, endpoint:<id>, engine:<instance>:<tenant>, ...
    severity: Mapped[str] = mapped_column(String(10))                          # error | warning
    whose: Mapped[str] = mapped_column(String(10))                             # phone | site | photon | carrier | config
    audience: Mapped[str] = mapped_column(String(10))                          # customer | staff
    words: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)
    since: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    cleared_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    close_reason: Mapped[Optional[str]] = mapped_column(String(60))
    # The notices (app/alerts.py, written by the monitor's sweep as the system, 0016): the organization's contacts' start and recovery
    # notices, and Photon staff's own (each audience has its own timing). Recorded whatever was sent (alerts off, nobody to tell, demo).
    notified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    recovery_notified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    staff_notified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    staff_recovery_notified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    acknowledged_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    note: Mapped[Optional[str]] = mapped_column(String(500))
    __table_args__ = (
        CheckConstraint(_one_of("kind", tuple(KINDS)), name="ck_problem_kind"),
        CheckConstraint(_one_of("audience", AUDIENCES), name="ck_problem_audience"),
        CheckConstraint(_one_of("whose", WHOSE), name="ck_problem_whose"),
        CheckConstraint(_one_of("severity", SEVERITIES), name="ck_problem_severity"),
        CheckConstraint("audience = 'staff' or tenant_id is not null", name="ck_problem_customer_tenant"),
        CheckConstraint("closed_at is null or cleared_at is not null", name="ck_problem_closed"),
        CheckConstraint("(acknowledged_at is null) = (acknowledged_by is null) and (note is null or acknowledged_at is not null)",
                        name="ck_problem_acknowledged"),
        Index("uq_problem_open", "kind", "subject", unique=True, postgresql_where=text("closed_at IS NULL")),
    )


class MonitorState(Base):
    """One row: the monitor's heartbeat. The worker tells staff "monitoring stopped" when `last_cycle_at` is more than 5 minutes old
    (decision 9). The system's only."""
    __tablename__ = "monitor_state"
    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, default=1)
    last_cycle_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_usage_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    host: Mapped[str] = mapped_column(String(120), default="")
    __table_args__ = (CheckConstraint("id = 1", name="ck_monitor_state_single"),)


# ---- alerts (docs/STEP5-PLAN.md §3.7, WP7; migration 0016) ----

class AlertSetting(Base):
    """An organization's alert settings (app/alerts.py): per site its confirm time, the per-phone alert (off by default), open hours only and
    a snooze; up to EXTRA_EMAILS_MAX extra addresses; the people who opted out of alert email. Its admins' and owners', changed in their own
    name; a person limited to some sites changes only theirs (the route's check)."""
    __tablename__ = "alert_setting"
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    sites: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)         # {site id: {confirm_min, phone_offline_min, open_hours_only, snoozed_until}}
    extra_emails: Mapped[List[str]] = mapped_column(JSONB, default=list)
    optouts: Mapped[List[str]] = mapped_column(JSONB, default=list)            # person ids
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AlertMail(Base):
    """One alert email (the outbox and the recent-alerts list): recorded, with its words, before it is sent, so a monitor stopped while
    sending sends it after its restart, once. `tenant_id` is the organization it is about (null for Photon staff's, and for one email covering
    several organizations: staff's to read). `exempt`: it tells of 911 (a call, or the emergency route down), so no ceiling holds it."""
    __tablename__ = "alert_mail"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    audience: Mapped[str] = mapped_column(String(10))                          # partner | staff
    event: Mapped[str] = mapped_column(String(10))                             # start | recovery | digest
    problem_ids: Mapped[List[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    to_person_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    to_address: Mapped[str] = mapped_column(String(320), default="")
    subject: Mapped[str] = mapped_column(String(200), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    exempt: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(10))                            # queued | sent | skipped | failed
    reason: Mapped[Optional[str]] = mapped_column(String(200))
    reference: Mapped[Optional[str]] = mapped_column(String(200))              # Postmark's message id
    tries: Mapped[int] = mapped_column(Integer, default=0)
    next_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint(_one_of("audience", MAIL_AUDIENCES), name="ck_alert_mail_audience"),
        CheckConstraint(_one_of("event", MAIL_EVENTS), name="ck_alert_mail_event"),
        CheckConstraint(_one_of("status", MAIL_STATUSES), name="ck_alert_mail_status"),
        Index("ix_alert_mail_tenant_id", "tenant_id", "created_at"),
        Index("ix_alert_mail_queued", "created_at", postgresql_where=text("status = 'queued'")),
        Index("ix_alert_mail_created_at", "created_at"),
        Index("ix_alert_mail_problem_ids", "problem_ids", postgresql_using="gin"),
    )


# ---- moving numbers in from another provider (docs/PORTING.md; migration 0035) ----

PORT_STATES = ("draft", "waiting", "attention", "confirmed", "moving", "canceling", "done", "canceled")


class PortRequest(Base):
    """One transfer: an organization's numbers on their way from the old provider to Photon's Telnyx account. It can be several orders there (`PortOrder`). The system's
    own, as the three tables after it: the API's role has no privilege on any, so what a customer's route says of a transfer is what app/carrier/ports.py picks for
    it. The account number and the PIN are sealed, never answered, and deleted when it ends."""
    __tablename__ = "port_request"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    state: Mapped[str] = mapped_column(String(12), default="draft")                   # PORT_STATES: the worst of its orders'
    note: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    created_by_label: Mapped[str] = mapped_column(String(320), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    holder: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)               # {name, signer, billing_number, address: {street, unit, city, state, zip}}
    account_number_sealed: Mapped[str] = mapped_column(Text, default="")
    pin_sealed: Mapped[str] = mapped_column(Text, default="")
    replaced_sealed: Mapped[List[str]] = mapped_column(JSONB, default=list)            # account numbers and PINs that were corrected here: kept so that Telnyx's words about them stay hidden
    scope: Mapped[Dict[str, Any]] = mapped_column(JSONB, default=dict)                # {type: full | partial, rest: keep | disconnect, new_billing_number}
    details_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))   # when what the letter is printed with last changed
    day_wished: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    untold: Mapped[bool] = mapped_column(Boolean, default=False)                      # something saved here has not reached Telnyx
    record_state: Mapped[str] = mapped_column(String(8), default="none")              # none | asked | got | failed: the old provider's record
    record_ref: Mapped[str] = mapped_column(String(40), default="")                   # Telnyx's customer service record id
    record_asked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    record_detail: Mapped[str] = mapped_column(String(300), default="")
    record: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB(none_as_null=True))          # {provider, numbers, holder} without the account number
    record_account_sealed: Mapped[str] = mapped_column(Text, default="")
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    submitted_by_label: Mapped[str] = mapped_column(String(320), default="")
    cancel_asked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancel_asked_by_label: Mapped[str] = mapped_column(String(320), default="")
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))    # done or canceled
    checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))   # when its orders were last read at Telnyx
    error: Mapped[str] = mapped_column(String(400), default="")
    busy_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))   # one request or pass at a time talks to Telnyx about it
    comments: Mapped[List[Dict[str, str]]] = mapped_column(JSONB, default=list)       # [{at, from: photon | telnyx, text}]
    __table_args__ = (CheckConstraint(_one_of("state", PORT_STATES), name="ck_port_request_state"),
                      CheckConstraint(_one_of("record_state", ("none", "asked", "got", "failed")), name="ck_port_request_record_state"))


class PortOrder(Base):
    """One of a transfer's orders at Telnyx, as last read there. `day_confirmed` only while Telnyx's status says the day is confirmed: never a wish."""
    __tablename__ = "port_order"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    ref: Mapped[str] = mapped_column(String(40), unique=True)                         # Telnyx's porting order id
    status: Mapped[str] = mapped_column(String(40), default="")                       # Telnyx's own word
    problems: Mapped[List[Dict[str, Any]]] = mapped_column(JSONB, default=list)       # [{code, text, fixes, paper}]
    problem_since: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    day_wished: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    day_confirmed: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    support_key: Mapped[str] = mapped_column(String(60), default="")
    letter_ref: Mapped[str] = mapped_column(String(40), default="")                   # Telnyx's ids of the papers on this order
    bill_ref: Mapped[str] = mapped_column(String(40), default="")
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))      # when it was last sent, before Telnyx was asked
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PortNumber(Base):
    """A number of a transfer. `open`: its transfer isn't over for it; a number is in one open transfer at most (a unique index)."""
    __tablename__ = "port_number"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    order_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    number: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(12), default="draft")
    open: Mapped[bool] = mapped_column(Boolean, default=True)
    arrived_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    __table_args__ = (CheckConstraint(_one_of("state", PORT_STATES), name="ck_port_number_state"),
                      CheckConstraint("open = (state not in ('done', 'canceled'))", name="ck_port_number_open"),
                      Index("uq_port_number_open", "number", unique=True, postgresql_where=text("open")))


class PortDocument(Base):
    """A paper of a transfer. The signed letter is kept here, sealed; of the bill only what it was: Telnyx has the file. A newer one doesn't replace the row: the letter that
    was sent stays on record."""
    __tablename__ = "port_document"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    kind: Mapped[str] = mapped_column(String(8))                                      # letter | bill
    name: Mapped[str] = mapped_column(String(120), default="")
    content_type: Mapped[str] = mapped_column(String(40))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    signed_on: Mapped[Optional[date]] = mapped_column(Date)                           # the date on the paper
    sealed: Mapped[Optional[bytes]] = mapped_column(LargeBinary, deferred=True)
    uploaded_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    uploaded_by_label: Mapped[str] = mapped_column(String(320), default="")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (CheckConstraint("kind in ('letter', 'bill')", name="ck_port_document_kind"),
                      CheckConstraint("kind <> 'letter' OR (sealed IS NOT NULL AND signed_on IS NOT NULL)", name="ck_port_document_letter"))
