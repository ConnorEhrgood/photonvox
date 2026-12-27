"""Platform > Transfers: moving a customer's numbers in from another provider (docs/PORTING.md), and the one route where the customer sees how it stands. Off unless
NUMBER_TRANSFERS is true: then every route here is "not found".

Photon staff do all of it (`platform_admin`); only the directory's platform administrators send a transfer or cancel one: it takes a customer's numbers from their
provider. What happens is app/carrier/ports.py's, what is told app/carrier/port_views.py's. Every route as the system: the API's role has no privilege on these tables."""
from __future__ import annotations

import logging
import re
import uuid
from datetime import date, datetime
from typing import Annotated, Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, SecretStr, StringConstraints

from app.carrier import port_rules, port_views, ports, telnyx_ports
from app.carrier.service import Actor
from app.config import settings
from app.db import SystemSession
from app.deps import Ctx, Who, platform_admin, require, require_administrator
from app.document.model import E164

LINE = r"^[^\x00-\x1f\x7f<>]*$"
VIEW = "vox.phone_system.view"


class WithoutFileNames(logging.Filter):
    """The web server's access log names the address of every request, and a paper's name is in it, often with the customer's: it stays out."""
    NAME = re.compile(r"(/platform/transfers/[^?\s]*\?)[^\s]*")

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(self.NAME.sub(r"\1…", a) if isinstance(a, str) else a for a in record.args)
        return True


logging.getLogger("uvicorn.access").addFilter(WithoutFileNames())


def switched_on() -> None:
    if not settings.number_transfers:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "off", "detail": "Moving numbers in from another provider is not switched on here."})


def staff(who: Who = Depends(platform_admin), _on: None = Depends(switched_on)) -> Who:
    """Photon staff, and the feature is on: in this order, so a stranger learns nothing of the setting."""
    return who


def sender(who: Who = Depends(staff)) -> Who:
    require_administrator(who, "send or cancel a transfer")
    return who


router = APIRouter(prefix="/platform/transfers")
customer = APIRouter()


def _actor(who: Who) -> Actor:
    return Actor(who.id, who.label)


def text(most: int) -> Any:
    return Annotated[str, StringConstraints(strip_whitespace=True, max_length=most, pattern=LINE)]


# A phone number as people type it, or nothing.
Number = Annotated[str, BeforeValidator(lambda v: "" if v is None else telnyx_ports.e164(v) or v), StringConstraints(pattern=rf"^$|{E164}")]


class CheckIn(BaseModel):
    numbers: List[str] = Field(min_length=1, max_length=port_rules.NUMBERS_MAX)


class StartIn(CheckIn):
    model_config = ConfigDict(extra="forbid")
    tenant_id: uuid.UUID
    note: text(200) = ""          # type: ignore[valid-type]


class AddressIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    street: text(200) = ""        # type: ignore[valid-type]
    unit: text(60) = ""           # type: ignore[valid-type]
    city: text(100) = ""          # type: ignore[valid-type]
    state: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^\s*([A-Za-z]{2})?\s*$")] = ""
    zip: str = Field("", pattern=r"^([0-9]{5}(-[0-9]{4})?)?$")


class HolderIn(BaseModel):
    """The account at the old provider, as its record has it. Only what is sent changes; "" takes a field out."""
    model_config = ConfigDict(extra="forbid")
    name: Optional[text(200)] = None                             # type: ignore[valid-type]
    signer: Optional[text(200)] = None                           # type: ignore[valid-type]
    billing_number: Number = ""
    account_number: Optional[SecretStr] = Field(None, max_length=60)
    pin: Optional[SecretStr] = Field(None, max_length=30)
    address: Optional[AddressIn] = None


class ScopeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Optional[Literal["full", "partial"]] = None
    rest: Optional[Literal["keep", "disconnect"]] = None
    new_billing_number: Number = ""


class ChangeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    holder: Optional[HolderIn] = None
    scope: Optional[ScopeIn] = None
    day: Optional[AwareDatetime] = None
    note: Optional[text(200)] = None                             # type: ignore[valid-type]
    from_record: bool = False
    based_on: Optional[str] = Field(None, max_length=40)         # the transfer's `version` as the page read it: refused when somebody changed it since


class RecordIn(BaseModel):
    customer_agreed: bool = False


class CommentIn(BaseModel):
    text: str = Field(max_length=2000, pattern=r"^[^\x00-\x08\x0b-\x1f\x7f]*[^\x00-\x20\x7f][^\x00-\x08\x0b-\x1f\x7f]*$")       # something, and no control characters but a new line


@router.get("")
def transfers(who: Who = Depends(staff)) -> List[Dict[str, Any]]:
    with SystemSession() as s:
        return port_views.rows(s)


@router.post("/check")
def check(body: CheckIn, who: Who = Depends(staff)) -> List[Dict[str, Any]]:
    with SystemSession() as s:
        return ports.check(s, body.numbers)


@router.post("", status_code=201)
def start(body: StartIn, who: Who = Depends(staff)) -> Dict[str, Any]:
    with SystemSession() as s:
        return port_views.view(s, ports.start(s, _actor(who), body.tenant_id, body.numbers, body.note), who.is_platform_admin)


@router.get("/{transfer_id}")
def transfer(transfer_id: uuid.UUID, who: Who = Depends(staff)) -> Dict[str, Any]:
    with SystemSession() as s:
        return port_views.view(s, ports.request(s, transfer_id), who.is_platform_admin)


def _holder(h: HolderIn) -> Dict[str, Any]:
    out = h.model_dump(exclude_unset=True, exclude_none=True)
    return {k: v.get_secret_value().strip() if isinstance(v, SecretStr) else v for k, v in out.items()}


@router.patch("/{transfer_id}")
def change(transfer_id: uuid.UUID, body: ChangeIn, who: Who = Depends(staff)) -> Dict[str, Any]:
    with SystemSession() as s:
        r = ports.edit(s, _actor(who), transfer_id, holder=_holder(body.holder) if body.holder is not None else None, scope=body.scope.model_dump() if body.scope is not None else None,
                       day=body.day, set_day="day" in body.model_fields_set, note=body.note, from_record=body.from_record, based_on=body.based_on)
        return port_views.view(s, r, who.is_platform_admin)


@router.post("/{transfer_id}/record", status_code=202)
def record(transfer_id: uuid.UUID, body: RecordIn, who: Who = Depends(staff)) -> Dict[str, Any]:
    with SystemSession() as s:
        return port_views.view(s, ports.ask_record(s, _actor(who), transfer_id, body.customer_agreed), who.is_platform_admin)


def _file(content: bytes, media_type: str, filename: str) -> Response:
    """A file for the person who asked, never kept on the way and never shown as a page."""
    return Response(content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


@router.get("/{transfer_id}/letter")
def letter(transfer_id: uuid.UUID, order: Optional[uuid.UUID] = None, who: Who = Depends(staff)) -> Response:
    with SystemSession() as s:
        return _file(ports.letter(s, transfer_id, order), "application/pdf", "letter-to-sign.pdf")


@router.put("/{transfer_id}/papers/{kind}")
async def paper(transfer_id: uuid.UUID, kind: Literal["letter", "bill"], request: Request, name: str = Query("", max_length=300), signed_on: Optional[date] = None,
                who: Who = Depends(staff)) -> Dict[str, Any]:
    """The file is the body. It is read only as far as a paper may be long."""
    content = bytearray()
    async for part in request.stream():
        content += part
        if len(content) > port_rules.PAPER_MAX:
            break
    # The last part of a path, without what a file name can't have here.
    shown = re.sub(r"[\x00-\x1f\x7f<>\"]", "", re.split(r"[\\/]", name)[-1]).strip()

    def keep() -> Dict[str, Any]:
        with SystemSession() as s:
            return port_views.view(s, ports.add_paper(s, _actor(who), transfer_id, kind, bytes(content), shown or kind, signed_on), who.is_platform_admin)
    return await run_in_threadpool(keep)


@router.get("/{transfer_id}/papers/letter")
def signed_letter(transfer_id: uuid.UUID, who: Who = Depends(staff)) -> Response:
    with SystemSession() as s:
        content, content_type = ports.signed_letter(s, _actor(who), transfer_id)
    return _file(content, content_type, f"signed-letter.{content_type.split('/')[1]}")


@router.get("/{transfer_id}/days")
def days(transfer_id: uuid.UUID, who: Who = Depends(staff)) -> List[Dict[str, str]]:
    with SystemSession() as s:
        return ports.days(s, transfer_id)


@router.post("/{transfer_id}/submit")
def submit(transfer_id: uuid.UUID, confirm: Optional[int] = None, who: Who = Depends(sender)) -> Dict[str, Any]:
    with SystemSession() as s:
        return port_views.view(s, ports.send(s, _actor(who), transfer_id, confirm), who.is_platform_admin)


@router.post("/{transfer_id}/cancel")
def cancel(transfer_id: uuid.UUID, confirm: Optional[int] = None, who: Who = Depends(sender)) -> Dict[str, Any]:
    with SystemSession() as s:
        return port_views.view(s, ports.call_off(s, _actor(who), transfer_id, confirm), who.is_platform_admin)


@router.post("/{transfer_id}/comments", status_code=201)
def comment(transfer_id: uuid.UUID, body: CommentIn, who: Who = Depends(staff)) -> Dict[str, Any]:
    with SystemSession() as s:
        return port_views.view(s, ports.say(s, _actor(who), transfer_id, body.text), who.is_platform_admin)


@router.post("/{transfer_id}/refresh")
def refresh(transfer_id: uuid.UUID, who: Who = Depends(staff)) -> Dict[str, Any]:
    with SystemSession() as s:
        return port_views.view(s, ports.refresh(s, transfer_id), who.is_platform_admin)


@customer.get("/tenants/{tenant_id}/transfers")
def for_customer(ctx: Ctx = Depends(require(VIEW, sites=True)), _on: None = Depends(switched_on)) -> List[Dict[str, Any]]:
    """The organization's own numbers on their way here: which, how it stands, and the confirmed day. Its id comes from the person's checked access, never from the address alone."""
    with SystemSession() as s:
        return port_views.for_customer(s, ctx.tenant_id)
