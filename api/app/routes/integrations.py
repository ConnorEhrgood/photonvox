"""PhotonEntry's connection to PhotonVox (photonaccess docs/VOX.md, contract/vox/): the organization's admins make a token with scope
`vox:entry` (shown once, kept as a hash, revocable; app/tokens.py, which PhotonConsole's `vox:read` tokens share), and PhotonEntry reads
with it, never writing anything:

    GET /integrations/entry/v1/door-stations                          the published door stations, each with the SIP account its intercom uses
    GET /integrations/entry/v1/door-calls?station=&at=&window_s=      the station's call in progress at `at` (else the last one that ended within
                                                                      window_s before it) and who answered it

Door calls come from the engine: when each started and was answered, and by whom (the extension or number its call was bridged to), from
the lines the door's dial plan logs (vox-agent reads them); when each ended, from FusionPBX's call records (imported a few seconds after the hangup, so a call just ended may still read as in
progress). Call records are CPNI: a token reads only its own organization's door stations.
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import crypto, tokens
from app.throttle import Throttle
from app.db import SystemSession
from app.document.model import PhoneSystem as Document
from app.engine import service
from app.models import Access, EngineSecret, PbxInstance, Person, PhoneSystem, PhoneSystemVersion
from app.routes.platform import get_connect

log = logging.getLogger(__name__)
manage = APIRouter(prefix="/tenants/{tenant_id}/integrations")
entry = APIRouter(prefix="/integrations/entry/v1")

# The organization's admins make, list and revoke PhotonEntry's tokens (app/tokens.py; PhotonConsole's are app/routes/console.py's).
tokens.kind_routes(manage, tokens.ENTRY)

# PhotonEntry, with its token: the organization a live `vox:entry` token belongs to (app/tokens.py, which every product's token shares).
entry_tenant = tokens.token_tenant(tokens.ENTRY)


def _published(s: Session, tenant_id: uuid.UUID):
    """The organization's phone system, its engine and its published document (what is on the engine), or Nones."""
    ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == tenant_id)).scalar_one_or_none()
    if ps is None or ps.published_version is None:
        return None, None, None
    v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                   PhoneSystemVersion.number == ps.published_version)).scalar_one()
    return ps, s.get(PbxInstance, ps.instance_id), (Document.model_validate(v.document), v)


def _iso(t: Optional[datetime]) -> Optional[str]:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


@entry.get("/door-stations")
def door_stations(tenant_id: uuid.UUID = Depends(entry_tenant)) -> Dict[str, Any]:
    with SystemSession() as s:
        ps, instance, pub = _published(s, tenant_id)
        stations: List[Dict[str, Any]] = []
        if ps is not None:
            doc, version = pub
            sip = instance.sip_access or {}
            secrets_ = {e.label: e for e in s.execute(select(EngineSecret).where(EngineSecret.phone_system_id == ps.id)).scalars()}
            for key, d in sorted(doc.doors.items()):
                secret = secrets_.get(f"extension:{d.extension}")
                if secret is None:              # not on the engine yet (its first publish makes its password)
                    continue
                stations.append({"id": key, "name": d.name, "site_id": d.site, "extension": d.extension,
                                 "sip": {"server": ps.domain_name, "port": int(sip.get("port", 5060)), "transport": sip.get("transport", "udp"),
                                         "username": d.extension, "password": crypto.unseal(secret.sealed),
                                         "outbound_proxy": sip.get("outbound_proxy")},
                                 "updated_at": _iso(max(secret.created_at, version.created_at))})
        return {"organization_id": str(tenant_id), "stations": stations}


door_calls_throttle = Throttle(limit=60, window_s=60)
AT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|\+00:00)$")


@entry.get("/door-calls")
def door_calls(station: str = Query(..., max_length=64), at: str = Query(..., max_length=40), window_s: int = Query(60),
               tenant_id: uuid.UUID = Depends(entry_tenant), connect: service.Connect = Depends(get_connect)) -> Dict[str, Any]:
    if not AT.fullmatch(at) or not 1 <= window_s <= 600:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "at: an ISO 8601 UTC time; window_s: 1 to 600")
    if not door_calls_throttle.allow(str(tenant_id)):
        # Each answer reads the engine and its agent (audit VOX-A-4): an organization's token may not keep the engine's connections busy.
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many door-call questions; ask again in a minute.", headers={"Retry-After": "30"})
    when = datetime.fromisoformat(at.replace("Z", "+00:00"))
    moment = int(when.timestamp())
    with SystemSession() as s:
        ps, instance, pub = _published(s, tenant_id)
        door = pub[0].doors.get(station) if ps is not None else None
        if door is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        doc = pub[0]
        eng, agent = connect(instance)
        try:
            logged = agent.door_calls(ps.domain_name, door.extension, moment - 3600)
            with eng.connect() as c:
                # By the calls the door logged, or (the log rotated) by the door as the caller: FusionPBX's record names the extension that
                # answered in extension_uuid when one did, so the caller's number is what says it was the door's.
                records = c.execute(text(
                    "select xml_cdr_uuid::text as call, start_epoch, answer_epoch, end_epoch from v_xml_cdr where domain_uuid = :d and "
                    "(xml_cdr_uuid::text = any(:ids) or (caller_id_number = :e and end_epoch >= :lo and start_epoch <= :hi))"),
                    {"d": str(ps.domain_uuid), "ids": [x["call"] for x in logged], "e": door.extension, "lo": moment - window_s, "hi": moment}).mappings().all()
        except Exception as e:  # noqa: BLE001 - the engine or its agent did not answer: PhotonEntry asks again
            log.warning("door-calls for %s station %s failed: %s: %s", tenant_id, station, type(e).__name__, e)     # for Photon staff
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The phone system's engine did not answer; ask again.") from e
        finally:
            eng.dispose()
        calls: Dict[str, Dict[str, Any]] = {}
        for x in logged:
            calls[x["call"]] = {"call": x["call"], "start": x["started"] or x["answered"], "answer": x["answered"], "end": None,
                                "callee": x["callee"]}
        for r in records:
            c = calls.setdefault(r["call"], {"call": r["call"], "callee": None})
            c["start"] = int(r["start_epoch"]) if r["start_epoch"] else c.get("start")
            c["answer"] = int(r["answer_epoch"]) if r["answer_epoch"] else c.get("answer")
            c["end"] = int(r["end_epoch"]) if r["end_epoch"] else None
        live = [c for c in calls.values() if c.get("start") is not None and c["start"] <= moment and (c["end"] is None or c["end"] >= moment)]
        ended = [c for c in calls.values() if c.get("end") is not None and moment - window_s <= c["end"] < moment]
        chosen = max(live, key=lambda c: c["start"]) if live else (max(ended, key=lambda c: c["end"]) if ended else None)
        if chosen is None:
            return {"organization_id": str(tenant_id), "station_id": station, "call": None}
        epoch = lambda t: _iso(datetime.fromtimestamp(t, timezone.utc)) if t else None       # noqa: E731
        return {"organization_id": str(tenant_id), "station_id": station,
                "call": {"id": chosen["call"], "started_at": epoch(chosen["start"]), "answered_at": epoch(chosen.get("answer")),
                         "ended_at": epoch(chosen.get("end")), "answered_by": _answered_by(s, tenant_id, doc, chosen)}}


def _answered_by(s: Session, tenant_id: uuid.UUID, doc: Document, c: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Who the door's call was bridged to: an extension, with its name and its directory person (by the user's email, among the organization's
    people); an outside number as its last four digits, never whole."""
    callee = re.sub(r"[^0-9]", "", c.get("callee") or "")
    if not callee:
        return None
    if len(callee) >= 7:
        return {"extension": "…" + callee[-4:], "name": "Outside number", "person_id": None}
    user = next((u for u in doc.users.values() if u.extension == callee), None)
    person = None
    if user is not None and user.email:
        person = s.execute(select(Person.id).join(Access, Access.person_id == Person.id)
                           .where(Access.tenant_id == tenant_id, func.lower(Person.email) == user.email.lower())).scalars().first()
    return {"extension": callee, "name": user.name if user else f"Extension {callee}", "person_id": str(person) if person else None}
