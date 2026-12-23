"""Platform > Upstreams and Number stock, for a carrier with an API (Telnyx; docs/TELNYX.md): the connection's status, the number search and order,
and each number's 911. Staff only (`platform_admin`), and ordering a number or removing its 911 registration only the directory's platform administrators
(`administrator`, December audit VOX-A-12). Every route as the system (the sealed key and the numbers' carrier state are the system's own),
every change audited by app/carrier/service.py. No route takes the API key: `manage carrier-set telnyx` reads it on standard input."""
from __future__ import annotations

import re
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from app.carrier import service
from app.carrier.telnyx import NumberQuery
from app.db import SystemSession
from app.deps import Who, administrator, platform_admin
from app.document.model import E164

router = APIRouter(prefix="/platform")


def _actor(who: Who) -> service.Actor:
    return service.Actor(who.id, who.label)


class OrderIn(BaseModel):
    number: str
    tenant_id: Optional[uuid.UUID] = None       # None: Photon's stock
    note: str = Field("", max_length=200)
    expect_monthly_cents: int = Field(ge=0)      # the price the confirm dialog quoted: an order at another price is refused
    expect_upfront_cents: int = Field(ge=0)
    adopt: bool = False                          # take a number the account already has (nothing is spent); without it such a number is refused


class E911In(BaseModel):
    location_id: uuid.UUID


@router.get("/carriers")
def carriers(who: Who = Depends(platform_admin)) -> List[Dict[str, Any]]:
    """The carriers as Platform shows them. No Telnyx call: a page load never spends a request."""
    with SystemSession() as s:
        return [service.status(s)]


@router.post("/carriers/telnyx/check")
def check(who: Who = Depends(platform_admin)) -> Dict[str, Any]:
    with SystemSession() as s:
        return service.check(s, _actor(who))


@router.get("/carriers/telnyx/numbers/search")
def search(state: str = Query("", pattern=r"^([A-Z]{2})?$"), area_code: str = Query("", pattern=r"^([2-9][0-9]{2})?$"), city: str = Query("", max_length=60),
           type: str = Query("local", pattern=r"^(local|toll_free)$"), limit: int = Query(20, ge=1, le=50),
           who: Who = Depends(platform_admin)) -> Dict[str, Any]:
    if not (state or area_code or city.strip()):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "need_a_filter", "detail": "Give a state, an area code or a city."})
    with SystemSession() as s:
        return service.search(s, NumberQuery(state, area_code, city.strip(), type, limit))


@router.post("/numbers/order")
def order(body: OrderIn, response: Response, who: Who = Depends(administrator)) -> Dict[str, Any]:
    """Buy a number from Telnyx (this spends Photon's money), or take one the account already has. 201 in service, 202 still being processed, 200 the
    number was already held; 409 already_on_account unless `adopt` is sent."""
    if not re.fullmatch(E164, body.number):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "bad_number", "detail": "A North American number in +1 form."})
    with SystemSession() as s:
        code, out = service.order_number(s, _actor(who), body.number, body.tenant_id, body.note, body.expect_monthly_cents, body.expect_upfront_cents,
                                        adopt_existing=body.adopt)
    response.status_code = code
    return out


@router.get("/numbers/{number}/e911/locations")
def e911_locations(number: str, who: Who = Depends(platform_admin)) -> List[Dict[str, Any]]:
    with SystemSession() as s:
        return service.locations(s, number)


@router.post("/numbers/{number}/e911")
def register_e911(number: str, body: E911In, response: Response, who: Who = Depends(platform_admin)) -> Dict[str, Any]:
    with SystemSession() as s:
        code, out = service.register_e911(s, _actor(who), number, body.location_id)
    response.status_code = code
    return out


@router.delete("/numbers/{number}/e911")
def remove_e911(number: str, confirm: Optional[str] = Query(None, max_length=20), who: Who = Depends(administrator)) -> Dict[str, Any]:
    """Turn 911 off for the number at Telnyx: only with `?confirm=<the number>` (422 confirm_required otherwise)."""
    with SystemSession() as s:
        return service.deregister_e911(s, _actor(who), number, confirm)


@router.post("/numbers/{number}/refresh")
def refresh(number: str, who: Who = Depends(platform_admin)) -> Dict[str, Any]:
    with SystemSession() as s:
        return service.refresh(s, _actor(who), number)
