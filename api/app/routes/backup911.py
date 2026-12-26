"""Platform > 911: the second way out for 911, line by line (docs/911-SECOND-WAY-OUT.md, part 2). Photon staff see here which phones' 911 calls have one,
through which two carriers, and set it, turn the order around or take it out. It is part of the phone system's document, so it is saved in the draft and
reaches the phones with the next publish, which proves everything again; a customer's own changes never touch it (app/document/policy.py). Every route as
the system: staff are no members of the organization. Every change is audited there."""
from __future__ import annotations

import uuid
from typing import Any, Dict, List, Mapping, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.carrier import CARRIERS, carrier, of_gateway
from app.compiler.compile import Context, backup_problems
from app.db import SystemSession
from app.deps import Who, platform_admin
from app.document.model import E164, EmergencyBackup, PhoneSystem as Document
from app.document.validate import Line, emergency_lines, problems
from app.emergency import address_line, published
from app.engine import service
from app.models import EmergencyLocation, HeldNumber, PbxInstance, PhoneSystem, Site, Tenant, utcnow

router = APIRouter(prefix="/platform/911-ways")


def _way(b: Optional[EmergencyBackup]) -> Optional[Dict[str, Any]]:
    return {"carrier": b.carrier, "carrier_label": carrier(b.carrier).label, "number": b.number, "leads": b.leads} if b else None


def _choices(ln: Line, doc: Document, ctx: Context, held: Mapping[str, str]) -> List[Dict[str, Any]]:
    """The organization's numbers this line could show on a second way out: another carrier's than the first, used for nothing else; each with what still
    stops it, in the words a publish would use (None: ready)."""
    taken = {x.number for x in emergency_lines(doc)} | {x.backup.number for x in emergency_lines(doc) if x.backup and x.path != ln.path}
    mine = ln.backup.number if ln.backup else None
    out = []
    for number, key in sorted(held.items()):
        c = carrier(key)
        if c.no_backup or c.gateway == ctx.emergency_gateway or number in taken or (number in doc.numbers and number != mine):
            continue
        found = backup_problems(_with(doc, ln, EmergencyBackup(carrier=key, number=number)), ctx)
        out.append({"number": number, "carrier": key, "carrier_label": c.label, "problem": next((p.message for p in found if p.path == f"{ln.path}.emergency_backup"), None)})
    return out


def _with(doc: Document, ln: Line, backup: Optional[EmergencyBackup]) -> Document:
    """The document with this line's second way out set (or taken out), and the number it shows ringing what the line's own 911 number rings."""
    part, key = ln.path.split(".", 1)
    items = getattr(doc, part)
    new = doc.model_copy(update={part: {**items, key: items[key].model_copy(update={"emergency_backup": backup})}})
    if backup is None or ln.number not in doc.numbers:
        return new                          # taken out: the number goes on ringing the site, since the 911 center may still call it back
    return new.model_copy(update={"numbers": {**doc.numbers, backup.number: doc.numbers[ln.number]}})


def _organization(s: Session, ps: PhoneSystem, tenant: Tenant) -> Dict[str, Any]:
    doc = Document.model_validate(service.numbered(s, ps, ps.draft))
    ctx = service.context(s, ps, s.get(PbxInstance, ps.instance_id))
    live = {ln.path: ln.backup for ln in emergency_lines(Document.model_validate(published(s, ps) or {"version": 1}))}
    held = dict(s.execute(select(HeldNumber.number, HeldNumber.carrier).where(HeldNumber.tenant_id == ps.tenant_id)).all())
    sites = dict(s.execute(select(Site.id, Site.name).where(Site.tenant_id == ps.tenant_id)).all())
    where = {(str(x.site_id), x.key): address_line(x.address) for x in s.execute(select(EmergencyLocation).where(EmergencyLocation.tenant_id == ps.tenant_id)).scalars()}
    stops: Dict[str, List[str]] = {}
    for p in [*problems(doc, ctx.validated_locations, ctx.assigned_numbers, adopted=ctx.adopted, apps=ctx.apps), *backup_problems(doc, ctx)]:
        stops.setdefault(p.path, []).append(p.message)
    first = of_gateway(ctx.emergency_gateway)
    return {"tenant_id": str(ps.tenant_id), "organization": tenant.name, "published": ps.published_version is not None, "held": service.held(ps),
            "first": {"carrier": first.key, "carrier_label": first.label}, "after_s": ctx.backup_after_s,
            "lines": [{"path": ln.path, "site": sites.get(uuid.UUID(ln.site), ""), "name": ln.name, "number": ln.number,
                       "address": where.get((ln.site, doc.sites[ln.site].emergency_location)), "second": _way(ln.backup),
                       # What the phones do now, when it is not what the draft says: a change that waits for a publish.
                       "waiting": live.get(ln.path) != ln.backup, "live": _way(live.get(ln.path)),
                       "problems": stops.get(f"{ln.path}.emergency_backup", []), "choices": _choices(ln, doc, ctx, held)} for ln in emergency_lines(doc)]}


@router.get("")
def ways(who: Who = Depends(platform_admin)) -> Dict[str, Any]:
    """Every organization's 911 lines with their first and second way out, and the carriers as a second way (why not, where not). No carrier is asked."""
    with SystemSession() as s:
        rows = s.execute(select(PhoneSystem, Tenant).join(Tenant, Tenant.id == PhoneSystem.tenant_id).where(Tenant.demo.is_(False), Tenant.status == "active")
                         .order_by(Tenant.name)).all()
        return {"carriers": [{"key": c.key, "label": c.label, "test": c.test_911, "why_not": c.no_backup} for c in CARRIERS.values()],
                "organizations": [_organization(s, ps, t) for ps, t in rows]}


class WayIn(BaseModel):
    line: str = Field(max_length=80, pattern=r"^(sites|users)\.[a-z0-9_-]+$")
    number: Optional[str] = Field(None, pattern=E164)       # None: no second way out
    leads: bool = False                                     # the second carrier first


def _refuse(code: int, name: str, detail: str) -> HTTPException:
    return HTTPException(code, {"code": name, "detail": detail})


@router.put("/{tenant_id}")
def set_way(tenant_id: uuid.UUID, body: WayIn, who: Who = Depends(platform_admin)) -> Dict[str, Any]:
    """Give a line its second way out, turn the order around, or take it out, in the draft. Refused when a publish would refuse it: the number must be
    another carrier's than the first, held by the organization, in service, registered for 911 at the site's address, and used for nothing else."""
    with SystemSession() as s:
        ps, tenant = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == tenant_id)).scalar_one_or_none(), s.get(Tenant, tenant_id)
        if ps is None or tenant is None or tenant.demo:
            raise _refuse(status.HTTP_404_NOT_FOUND, "no_phone_system", "This organization has no phone system, or it is the demo's.")
        ps = service.lock(s, ps)
        doc = Document.model_validate(service.numbered(s, ps, ps.draft))
        ln = next((x for x in emergency_lines(doc) if x.path == body.line), None)
        if ln is None:
            raise _refuse(status.HTTP_404_NOT_FOUND, "no_line", "There is no such site or line with a 911 number of its own.")
        backup = None
        if body.number is not None:
            held = s.get(HeldNumber, body.number)
            if held is None or held.tenant_id != tenant_id:
                raise _refuse(status.HTTP_409_CONFLICT, "number_not_assigned", "This number is not assigned to the organization (Number stock).")
            if body.number in doc.numbers and body.number != (ln.backup.number if ln.backup else None) and doc.numbers[body.number] != doc.numbers.get(ln.number):
                raise _refuse(status.HTTP_409_CONFLICT, "number_in_use", f"{body.number} already rings something else in this phone system. Use a number nothing else uses, "
                              "so a 911 call back rings the right phones.")
            backup = EmergencyBackup(carrier=held.carrier, number=body.number, leads=body.leads)
        new = _with(doc, ln, backup)
        if backup is not None:
            ctx = service.context(s, ps, s.get(PbxInstance, ps.instance_id))
            path = f"{ln.path}.emergency_backup"
            stops = [p for p in [*problems(new, ctx.validated_locations, ctx.assigned_numbers, adopted=ctx.adopted, apps=ctx.apps), *backup_problems(new, ctx)] if p.path == path]
            if stops:
                raise _refuse(status.HTTP_409_CONFLICT, stops[0].code, stops[0].message)
        if new != doc:
            ps.draft, ps.draft_updated_at = new.model_dump(mode="json"), utcnow()
            audit.record(s, actor_id=who.id, actor_label=who.label, actor_source="platform", action="phone_system.second_911_way_set" if backup else
                         "phone_system.second_911_way_removed", tenant_id=tenant_id, target_type="phone_system", target_id=ps.id, line=ln.path, first=ln.number,
                         before=_way(ln.backup), after=_way(backup))
        s.commit()
        return _organization(s, ps, tenant)
