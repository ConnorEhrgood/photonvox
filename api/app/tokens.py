"""Integration tokens: how another Photon product reads one organization's PhotonVox (STEP5-PLAN §3.11, WP10; photonaccess docs/VOX.md).

An organization's admins make a token for one product, with one scope: PhotonEntry's `vox:entry` (its door stations, with their SIP
passwords, and who answered a door's call) or PhotonConsole's `vox:read` (the monitoring feed, read only). It is shown once, kept only as a
SHA-256 hash (`integration_token`, migration 0009), revocable, and ends by itself: after a year unless its maker chose otherwise (December
audit VOX-A-13; the ones made before that have no end and keep working). CRITICAL (tests/check_critical.py): this decides which organization a
token reads, and that a token of one scope never opens another product's routes.

- `kind_routes(router, kind)`: the organization's routes that make, list and revoke one kind's tokens. Organization-wide (`require`
  without sites): a token reads every site, so a person limited to some sites may not make, list or revoke one (audit VOX-A-5).
- `token_caller(kind)` / `token_tenant(kind)`: the dependency a product's routes take. 401 for no token, an unknown, a revoked or an ended one, and
  one of an organization the directory removed (audit XP-1); 403 for a live token of another scope. The first use each day is audited (audit
  VOX-A-12): a leaked token's use can be seen from PhotonVox's side too.
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, token_age
from app.db import SystemSession, get_db
from app.deps import Ctx, require
from app.models import IntegrationToken, Tenant, utcnow
from app.routes.phone_system import _who


@dataclass(frozen=True)
class Kind:
    """One product's tokens: its routes' path under /tenants/{id}/integrations, the capability that manages them, the scope they carry,
    how each token starts (so a pasted token says what it is) and the product's name (the default label, and the words of a refusal)."""
    path: str
    capability: str
    scope: str
    prefix: str
    product: str


ENTRY = Kind("/entry-tokens", "vox.entry.manage", "vox:entry", "pvx_entry_", "PhotonEntry")
CONSOLE = Kind("/console-tokens", "vox.console.manage", "vox:read", "pvx_console_", "PhotonConsole")
KINDS = (ENTRY, CONSOLE)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---- the organization's admins: make, list and revoke tokens ----

class NewToken(BaseModel):
    label: Optional[str] = Field(None, min_length=1, max_length=100, pattern=r"^[^<>%\x00-\x1f\x7f]+$")
    days: int = Field(token_age.DEFAULT_DAYS, ge=1, le=token_age.MAX_DAYS)          # how long it works


def token_json(t: IntegrationToken) -> Dict[str, Any]:
    """`warnings` (token_age): what its organization should look at; none on a revoked one."""
    return {"id": str(t.id), "label": t.label, "scope": t.scope, "hint": t.hint, "created_at": t.created_at.isoformat(),
            "revoked_at": t.revoked_at.isoformat() if t.revoked_at else None, "last_used_at": t.last_used_at.isoformat() if t.last_used_at else None,
            "expires_at": t.expires_at.isoformat() if t.expires_at else None, "warnings": [] if t.revoked_at else token_age.warnings(t, utcnow())}


def kind_routes(router: APIRouter, kind: Kind) -> None:
    """GET, POST and DELETE {path}/{token_id} on `router` (prefixed /tenants/{tenant_id}/integrations), for `kind`'s tokens only."""
    manage = require(kind.capability)

    def list_tokens(ctx: Ctx = Depends(manage), db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
        rows = db.execute(select(IntegrationToken).where(IntegrationToken.tenant_id == ctx.tenant_id, IntegrationToken.scope == kind.scope)
                          .order_by(IntegrationToken.created_at)).scalars()
        return [token_json(t) for t in rows]

    def make_token(body: NewToken, ctx: Ctx = Depends(manage), db: Session = Depends(get_db)) -> Dict[str, Any]:
        """The token is in this answer only: PhotonVox keeps its hash."""
        token = kind.prefix + secrets.token_urlsafe(32)
        label, now = body.label or kind.product, utcnow()
        t = IntegrationToken(tenant_id=ctx.tenant_id, scope=kind.scope, label=label, token_hash=token_hash(token), hint=token[-4:],
                             created_by=ctx.who.id, created_at=now, expires_at=now + timedelta(days=body.days))
        db.add(t)
        db.flush()
        audit.record(db, **_who(ctx), action="integration.token_made", target_type="integration_token", target_id=t.id, scope=kind.scope,
                     label=label, expires_at=t.expires_at.isoformat())
        db.commit()
        return {**token_json(t), "token": token}

    def revoke_token(token_id: uuid.UUID, ctx: Ctx = Depends(manage), db: Session = Depends(get_db)) -> Dict[str, Any]:
        t = db.get(IntegrationToken, token_id)
        if t is None or t.tenant_id != ctx.tenant_id or t.scope != kind.scope:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        if t.revoked_at is None:
            t.revoked_at = utcnow()
            audit.record(db, **_who(ctx), action="integration.token_revoked", target_type="integration_token", target_id=t.id)
            db.commit()
        return token_json(t)

    name = kind.product.lower()
    router.add_api_route(kind.path, list_tokens, methods=["GET"], name=f"list_{name}_tokens")
    router.add_api_route(kind.path, make_token, methods=["POST"], status_code=201, name=f"make_{name}_token")
    router.add_api_route(kind.path + "/{token_id}", revoke_token, methods=["DELETE"], name=f"revoke_{name}_token")


# ---- another product, with its token ----

@dataclass(frozen=True)
class Caller:
    """Who is reading: the organization the token belongs to, and the token itself (a throttle counts per token)."""
    tenant_id: uuid.UUID
    token_id: uuid.UUID


def token_caller(kind: Kind) -> Callable[..., Caller]:
    def caller(authorization: Optional[str] = Header(None)) -> Caller:
        unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "Unauthorized", headers={"WWW-Authenticate": "Bearer"})
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise unauthorized
        with SystemSession() as s:
            t = s.execute(select(IntegrationToken).where(IntegrationToken.token_hash == token_hash(token.strip()))).scalar_one_or_none()
            if t is None or t.revoked_at is not None or token_age.ended(t, utcnow()):
                raise unauthorized
            if t.scope != kind.scope:
                raise HTTPException(status.HTTP_403_FORBIDDEN, f"This token is not for {kind.product}")
            tenant = s.get(Tenant, t.tenant_id)
            if tenant is None or tenant.status == "removed":
                raise unauthorized
            now = utcnow()
            new_day = t.last_used_at is None or t.last_used_at.date() != now.date()
            if new_day:
                audit.record(s, actor_id=None, actor_label=f"{kind.product} token …{t.hint}", actor_source="token",
                             action="integration.token_used", tenant_id=t.tenant_id, target_type="integration_token", target_id=t.id)
            if new_day or now - t.last_used_at > timedelta(minutes=1):
                t.last_used_at = now
                s.commit()
            return Caller(t.tenant_id, t.id)
    return caller


def token_tenant(kind: Kind) -> Callable[..., uuid.UUID]:
    """The organization a live token of `kind` belongs to (token_caller without the token's own id)."""
    caller = token_caller(kind)

    def tenant(c: Caller = Depends(caller)) -> uuid.UUID:
        return c.tenant_id
    return tenant
