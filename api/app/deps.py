from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, FrozenSet, Optional, Set, Tuple

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import access, rls
from app.access import Grant
from app.config import settings
from app.db import SystemSession, get_db
from app.models import Access, Person, Tenant, utcnow
from app.oidc import TokenError, TokenVerifier, default_verifier
from app.sync import DirectoryFactory, resolve
from app.throttle import Throttle
from photonid_directory_client import DirectoryClient, DirectoryError, is_signed_out, signed_in_at
from photonid_directory_client.projection import Projection


def get_verifier() -> TokenVerifier:  # overridden in tests
    return default_verifier()


def _make_directory_client(projection: Projection, timeout_s: Optional[float] = None) -> DirectoryClient:
    return DirectoryClient(settings.directory_url, f"{settings.directory_client_id}.{settings.directory_client_secret}", projection,
                           notice_secrets=settings.notice_secrets, timeout_s=timeout_s or settings.directory_timeout_s)


def get_directory() -> Optional[DirectoryFactory]:  # overridden in tests
    """A function that builds the directory client over a projection, or None where no directory is configured (a developer's machine with nothing
    to sync from). The projection is a database session's business, so the client is built where the session is."""
    return _make_directory_client if settings.directory_url else None


def _bearer(authorization: Optional[str]) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token", headers={"WWW-Authenticate": "Bearer"})
    return authorization[7:].strip()


@dataclass(frozen=True)
class Who:
    """The signed-in person, as far as a request needs to know them."""
    id: uuid.UUID
    sub: str
    name: str
    email: str
    is_staff: bool              # Photon staff: the platform pages, and seeing across organizations
    is_platform_admin: bool     # the directory's platform administrator: Photon staff who may also spend its money and take a 911 registration away
    signed_in_at: Optional[datetime] = None     # when the sign-in behind their token was made (not the token: that one is renewed)

    @property
    def label(self) -> str:
        return self.name or self.email or str(self.id)


# A first sign-in asks the directory who this is. A person we cannot place asks again every few seconds from the sign-in page; this keeps that
# from becoming a stream of requests to the directory. Keyed by the verified `sub`, which a stranger cannot choose.
resolve_throttle = Throttle(limit=6, window_s=60)


def _pending(detail: str = "Your access is being set up. Try again in a minute.") -> HTTPException:
    return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail={"code": "access_pending", "detail": detail}, headers={"Retry-After": "30"})


def _no_access() -> HTTPException:
    return HTTPException(status.HTTP_403_FORBIDDEN, detail={"code": "no_access", "detail": "This account has no access to PhotonVox."})


def _known(sub: str) -> Optional[Person]:
    with SystemSession() as s:   # nobody is identified yet, so the lookup is the system's
        return s.execute(select(Person).where(Person.sub == sub)).scalar_one_or_none()


def _unauthorized(detail: str = "Invalid token") -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail, headers={"WWW-Authenticate": "Bearer"})


# The routes a native app's token may call: its own enrollment and nothing else (docs/A3-SIGNIN.md). (method, route path template)
APP_ROUTES: FrozenSet[Tuple[str, str]] = frozenset({
    ("GET", "/me"),
    ("GET", "/tenants/{tenant_id}/me/lines"),
    ("POST", "/tenants/{tenant_id}/me/devices"),
    ("DELETE", "/me/devices/{device_id}"),
})


def _app_may_call(request: Optional[Request]) -> bool:
    """Is this request one of APP_ROUTES? No request or no matched route: no (fails closed)."""
    if request is None:
        return False
    route = request.scope.get("route")
    return route is not None and (request.method, getattr(route, "path", "")) in APP_ROUTES


def _verified(authorization: Optional[str], verifier: TokenVerifier, any_client: bool, request: Optional[Request] = None) -> Dict[str, Any]:
    try:
        claims = verifier.verify(_bearer(authorization))
    except TokenError:
        raise _unauthorized()
    client = claims.get("client_id") or claims.get("azp")
    # A token PhotonID issued to another app (it can carry PhotonVox's audience: the account app asks for it) is accepted only where that app
    # is meant to call: the home dashboard's summary (any_client). Everywhere else, only PhotonVox's own web client, and a native app's client
    # (OIDC_APP_CLIENT_IDS) on its own enrollment routes (APP_ROUTES).
    if settings.oidc_web_client_id and not any_client and client != settings.oidc_web_client_id:
        if not (client in settings.app_client_ids and _app_may_call(request)):
            raise _unauthorized("This token was issued to another app")
    return claims


def current_person(
    request: Request,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
    verifier: TokenVerifier = Depends(get_verifier),
    directory: Optional[DirectoryFactory] = Depends(get_directory),
) -> Who:
    return _person(_verified(authorization, verifier, False, request), db, directory)


def current_person_any_app(
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
    verifier: TokenVerifier = Depends(get_verifier),
    directory: Optional[DirectoryFactory] = Depends(get_directory),
) -> Who:
    """As current_person, for the routes another Photon app may call with the person's own token (GET /v1/summary)."""
    return _person(_verified(authorization, verifier, True), db, directory)


def _person(claims: Dict[str, Any], db: Session, directory: Optional[DirectoryFactory]) -> Who:
    sub = str(claims["sub"])
    person = _known(sub)
    if person is None:
        # Never seen: the directory may have invited them a moment ago and its notice not yet arrived. Ask once, briefly.
        if directory is None or not resolve_throttle.allow(sub):
            raise _pending()
        try:
            with SystemSession() as s:
                known = resolve(s, directory, sub, settings.directory_resolve_timeout_s)
        except DirectoryError:
            raise _pending()
        person = _known(sub) if known else None
        if person is None:
            raise _no_access()
    if not person.active:
        raise _no_access()
    if is_signed_out(claims, person.signed_out_before):
        # Signed out everywhere (a lost phone, a stolen account). PhotonID goes on renewing the tokens of a browser or phone that was signed in, so it is the time of
        # the sign-in that counts, not the token's (photonid docs/DIRECTORY.md, 6a).
        raise _unauthorized("You were signed out. Sign in again.")
    staff = bool(person.is_staff)          # from the directory only (decided 2026-11-13; the PLATFORM_ADMIN_SUBS fallback was removed 2026-11-14)
    rls.as_person(db, person.id, staff)
    made = signed_in_at(claims)
    return Who(person.id, sub, person.name, person.email, staff, bool(person.is_platform_admin), datetime.fromtimestamp(made, timezone.utc) if made is not None else None)


def platform_admin(who: Who = Depends(current_person)) -> Who:
    """Photon staff only (the directory's platform administrators and partner Photon's members)."""
    if not who.is_staff:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Photon staff only")
    return who


def administrator(who: Who = Depends(platform_admin)) -> Who:
    """The directory's platform administrators, not every member of partner Photon: what spends Photon's money, can't be undone, or takes a number's 911
    registration away (December audit VOX-A-12)."""
    require_administrator(who)
    return who


def require_administrator(who: Who) -> None:
    if not who.is_platform_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, {"code": "platform_administrators_only", "detail": "Only a platform administrator can order a number, "
                            "give one back to Telnyx, or remove a 911 registration. Ask one to do it. Nothing was changed."})


@dataclass(frozen=True)
class Ctx:
    """What a tenant-scoped request knows about the person: their grant in that organization."""
    who: Who
    tenant_id: uuid.UUID
    grant: Grant

    def can(self, capability: str, site_id: Optional[uuid.UUID] = None) -> bool:
        return access.allowed(self.grant, capability, utcnow(), site_id)

    def can_everywhere(self, capability: str) -> bool:
        """The capability for the whole organization (no site limit on the entry that gives it)."""
        return access.allowed_everywhere(self.grant, capability, utcnow())

    def reach(self, capability: str) -> Grant:
        """The grant narrowed to where the capability applies (its `reach_all` and `reach_sites` are that capability's)."""
        return access.narrowed(self.grant, capability)

    @property
    def capabilities(self) -> FrozenSet[str]:
        return access.capabilities(self.grant, utcnow())


def load_ctx(db: Session, who: Who, tenant_id: uuid.UUID) -> Optional[Ctx]:
    """The person's context in a tenant, or None if they have no live access there. An organization the directory removed or archived is
    served to nobody but Photon staff (audit VOX-A-2)."""
    row = db.execute(select(Access).where(Access.person_id == who.id, Access.tenant_id == tenant_id)).scalar_one_or_none()
    if row is None or not access.is_active(Grant.from_row(row), utcnow()):
        return None
    tenant = db.get(Tenant, tenant_id)
    if (tenant is None or tenant.status == "removed") and not who.is_staff:
        return None
    return Ctx(who, tenant_id, Grant.from_row(row))


READS = ("GET", "HEAD", "OPTIONS")


def _tenant_ctx(request: Request, tenant_id: uuid.UUID, who: Who, db: Session, while_suspended: bool) -> Ctx:
    ctx = load_ctx(db, who, tenant_id)
    if ctx is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if not while_suspended and request.method not in READS and not who.is_staff and db.get(Tenant, tenant_id).status != "active":
        raise HTTPException(status.HTTP_403_FORBIDDEN, {"code": "organization_suspended",
                            "detail": "This organization is suspended: its phone system keeps running, but nothing can be changed. Contact Photon."})
    return ctx


def tenant_ctx(request: Request, tenant_id: uuid.UUID, who: Who = Depends(current_person), db: Session = Depends(get_db)) -> Ctx:
    """404 (not 403) for organizations the caller has no access to, so organization ids can't be probed. A suspended organization is read
    only (audit VOX-A-2): nothing is saved or published until the directory makes it active again; Photon staff are not held back."""
    return _tenant_ctx(request, tenant_id, who, db, False)


def tenant_ctx_while_suspended(request: Request, tenant_id: uuid.UUID, who: Who = Depends(current_person), db: Session = Depends(get_db)) -> Ctx:
    """As tenant_ctx, but a suspended organization's people may still make this change: only signing a device out and canceling a pairing
    code, which take access away and never give any (docs/A1-PLAN.md §8.3). A removed organization stays 404."""
    return _tenant_ctx(request, tenant_id, who, db, True)


# Every `require` dependency made, with what it asks: tests walk every route through this (audit 2026-11-17 §3.1).
REQUIRED: Dict[Any, Tuple[str, bool]] = {}
# The `require` dependencies that also work while the organization is suspended: tests assert which routes use them.
WHILE_SUSPENDED: Set[Any] = set()


def require(capability: str, sites: bool = False, while_suspended: bool = False):
    """A dependency: the tenant context, provided the person has `capability` (403 otherwise).

    By default the route acts on the whole organization, so the capability must come from an entry covering the whole organization: a person
    limited to some sites is refused, whatever their role there (audit 2026-11-17 §3.1). `sites=True` marks a route that looks after sites
    itself (it lists only `visible_site_ids`, checks the site it acts on, or runs the site policy of app/document/policy.py): there the
    person's strongest role decides, and the route narrows. `while_suspended=True` lets the route change things in a suspended organization
    too (tenant_ctx_while_suspended); it is recorded in WHILE_SUSPENDED."""
    def dep(ctx: Ctx = Depends(tenant_ctx_while_suspended if while_suspended else tenant_ctx)) -> Ctx:
        if not (ctx.can(capability) if sites else ctx.can_everywhere(capability)):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not allowed")
        return ctx
    REQUIRED[dep] = (capability, sites)
    if while_suspended:
        WHILE_SUSPENDED.add(dep)
    return dep
