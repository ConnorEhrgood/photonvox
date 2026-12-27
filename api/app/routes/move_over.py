"""Reading a phone system from somebody's spreadsheet into the draft (docs/MOVE-OVER.md, "The spreadsheet"). Off unless MOVE_OVER_IMPORT is true: then every
route here is a 404. For people who may build in the whole organization; a list of a phone system is never one site's.

`check` answers everything that is wrong or worth knowing, with its file and line, and saves nothing. `draft` checks the same files again and puts them in the
draft, whole or not at all, and only onto the draft that was checked. **Neither publishes, touches an engine or a phone, or sends anything to a carrier or to
GDMS**: from here on it is a draft like any other, that somebody looks at and publishes. A new 911 address waits for Photon staff, as one typed on the Sites
page does."""
from __future__ import annotations

import uuid
from typing import Any, Dict, List, Tuple

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit
from app.carrier.e911 import address_hash
from app.config import settings
from app.db import get_db
from app.deps import Ctx, require
from app.emergency import address_line
from app.models import EmergencyLocation, HeldNumber, PhoneSystem, utcnow
from app.moveover import check as checking
from app.moveover.files import LEVELS, File, too_much
from app.moveover.sources import SOURCES, template
from app.routes.phone_system import BUILD, EMERGENCY, _allowed, _document, _kept, _new_problems, _ps, _summary, _to_change, _who
from app.routes.tenants import visible_sites
from app.engine import service
from app.throttle import Throttle

router = APIRouter(prefix="/tenants/{tenant_id}/move-over")
SHOWN = 500                                             # findings in one answer: more help nobody, and the number of them is said
read_throttle = Throttle(limit=30, window_s=60)         # files read, for each person: a million characters are a second's work


def switched_on() -> None:
    if not settings.move_over_import:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "off", "detail": "Reading a spreadsheet is not switched on here."})


def phone_system(ctx: Ctx = Depends(require(BUILD)), _on: None = Depends(switched_on), db: Session = Depends(get_db)) -> PhoneSystem:
    """The organization's phone system, if one can be built from a list: never one taken over in place, whose draft is the hand-built system itself."""
    ps = _ps(db, ctx)
    if ps.adoption is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "adopted", "detail": "This phone system was built by hand before PhotonVox managed it, so a "
                            "spreadsheet can't be read into it. Ask Photon."})
    return ps


class FileIn(BaseModel):
    name: str
    text: str


class FilesIn(BaseModel):
    source: str = "template"
    files: List[FileIn]


class DraftFilesIn(FilesIn):
    based_on: str = Field(min_length=1)          # the `draft_updated_at` the check answered: what somebody reviewed is what goes in


@router.get("")
def offered(ctx: Ctx = Depends(require(BUILD)), _on: None = Depends(switched_on)) -> Dict[str, Any]:
    """The formats that can be read, and the template's tables for download."""
    return {"sources": [{"key": s.key, "title": s.title} for s in SOURCES.values()], "tables": template()}


def _facts(db: Session, ctx: Ctx) -> checking.Facts:
    """What is this organization's: asked by its id, and row-level security says the same."""
    sites = {str(s.id): s.name for s in visible_sites(db, ctx, BUILD)}
    held = dict(db.execute(select(HeldNumber.number, HeldNumber.state).where(HeldNumber.tenant_id == ctx.tenant_id)).all())
    addresses: Dict[str, List[checking.Address]] = {}
    for loc in db.execute(select(EmergencyLocation).where(EmergencyLocation.tenant_id == ctx.tenant_id).order_by(EmergencyLocation.created_at)).scalars():
        addresses.setdefault(str(loc.site_id), []).append(checking.Address(loc.key, address_line(loc.address), address_hash(loc.address), loc.status))
    return checking.Facts(sites=sites, assigned=frozenset(held), addresses=addresses, same_address=address_hash,
                          porting=frozenset(n for n, state in held.items() if state == "porting"))


def _review(db: Session, ctx: Ctx, ps: PhoneSystem, body: FilesIn) -> Tuple[checking.Review, Dict[str, Any], Dict[str, Any]]:
    """(the review, the draft as it is now, what is answered)."""
    source = SOURCES.get(body.source)
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_source", "detail": "PhotonVox can't read that format."})
    files = [File(f.name, f.text) for f in body.files]
    reason = too_much(files)
    if reason:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "files", "detail": reason})
    if not read_throttle.allow(str(ctx.who.id)):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, {"code": "slow_down", "detail": "That was a lot of files in one minute. Wait a minute, then check again."})
    now = _document(service.numbered(db, ps, ps.draft)).model_dump(mode="json")
    tables, facts = source.read(files), _facts(db, ctx)
    r = checking.check(tables, now, facts)
    later: Dict[str, List[Dict[str, str]]] = {"problems": [], "notes": []}
    if r.right:
        # What stops a publish, not the draft (a 911 address Photon has not checked, calls that would go round forever), and what is worth knowing.
        later = _new_problems(db, ps, _document(now), _document(r.document))
        for p in later["problems"] + later["notes"]:
            for sid, name in facts.sites.items():
                p["path"] = p["path"].replace(sid, name)
    return r, now, {
        "files": tables.files, "right": r.right, "new": r.new, "counts": r.counts, "added": [{"table": t, "names": names} for t, names in r.added.items()],
        "findings": [{"file": f.file, "line": f.line, "column": f.column, "level": f.level, "message": f.message} for f in r.findings[:SHOWN]],
        "found": {level: sum(1 for f in r.findings if f.level == level) for level in LEVELS},
        "waiting": r.waiting, "phones": r.phones,
        "addresses": [{"site": facts.sites[a["site"]], "address": address_line(a["address"])} for a in r.new_addresses],
        "before_publishing": later["problems"], "worth_knowing": later["notes"], "draft_updated_at": ps.draft_updated_at.isoformat()}


@router.post("/check")
def check_files(body: FilesIn, ctx: Ctx = Depends(require(BUILD)), ps: PhoneSystem = Depends(phone_system), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """What these files would put into the draft, and every problem with its file and line. Nothing is saved."""
    return _review(db, ctx, ps, body)[2]


@router.post("/draft")
def into_the_draft(body: DraftFilesIn, ctx: Ctx = Depends(require(BUILD)), ps: PhoneSystem = Depends(phone_system), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The files into the draft: all of them, when nothing is wrong with them. Never published here."""
    ps = _to_change(db, ctx, body.based_on, "Nothing was saved. Check the files again, then put them in.")
    r, now, answer = _review(db, ctx, ps, body)
    if not r.right:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "rows_need_attention", "detail": "Some lines need attention. Nothing was saved.", "review": answer})
    if not r.new:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "nothing_new", "detail": "Everything in these files that can go into the draft is there already."})
    doc = _kept(_document(r.document), stored=ps.draft)
    _allowed(ctx, now, doc)
    if r.new_addresses and not ctx.can_everywhere(EMERGENCY):
        raise HTTPException(status.HTTP_403_FORBIDDEN, {"code": "not_allowed_change", "detail": "Your role doesn't include 911 addresses, and these files bring one."})
    ps.draft, ps.draft_updated_at = doc.model_dump(mode="json"), utcnow()
    for a in r.new_addresses:
        db.add(EmergencyLocation(tenant_id=ctx.tenant_id, site_id=uuid.UUID(a["site"]), key=a["key"], address=a["address"]))
        audit.record(db, **_who(ctx), action="emergency_location.added", target_type="site", target_id=a["site"], key=a["key"])
    try:
        db.flush()
    except IntegrityError:           # the Sites page takes no hold of the phone system: somebody gave this site its first 911 address there at this very moment
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "draft_changed", "detail": "Somebody gave one of these sites a 911 address meanwhile. Nothing was saved. "
                            "Check the files again."})
    # Counts only: whose names and numbers they are stays in the draft.
    audit.record(db, **_who(ctx), action="phone_system.files_read_into_draft", target_type="phone_system", target_id=ps.id, source=body.source,
                 new={t: c["new"] for t, c in r.counts.items() if c.get("new")}, waiting=len(r.waiting), addresses=len(r.new_addresses))
    db.commit()
    return {**answer, "phone_system": _summary(db, ps)}
