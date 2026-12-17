"""Adopting phones that are already in GDMS (Connor, 2026-12-12: HUEPC's phones, moved by hand from their own GDMS organization into Photon's).
**Read only toward GDMS:** `site/list`, `device/list` and `device/account/status`; nothing is pushed to an adopted phone (no template, no XML,
no account change, no removal) unless a later, explicit action asks.

Each device in the given GDMS site (and the sites under it) becomes a phone in PhotonVox, at the given directory site, marked adopted. Its user
is found by line 1: the SIP user id on account 1, when that account is on the phone system's own SIP domain, is an extension of the published
document. Run again, it updates what changed and reports what is gone; it never deletes.
"""
from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.document.model import PhoneSystem as Document
from app.gdms.client import GdmsClient
from app.models import GdmsConnection, GdmsSipServer, GdmsSite, Phone, PhoneSystem, PhoneSystemVersion, utcnow
from app.phones.enroll import _bare, gdms_view

LABEL = "adopted from GDMS"


class AdoptError(ValueError):
    pass


def _under(tree: List[Dict[str, Any]], root: int, inside: bool = False) -> Set[int]:
    """The site `root` and every site under it."""
    out: Set[int] = set()
    for node in tree:
        here = inside or int(node["id"]) == root
        if here:
            out.add(int(node["id"]))
        out |= _under(node.get("children") or [], root, here)
    return out


def line_one(status: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    return next((x for x in status.get("sipAccountInfoList") or [] if x.get("account") == 1), None)


def adopt(db: Session, client: GdmsClient, conn: GdmsConnection, ps: PhoneSystem, gdms_site_id: int, site_id: uuid.UUID,
          actor: str = LABEL) -> Dict[str, Any]:
    if ps.published_version is None:
        raise AdoptError("the phone system has no published version to match extensions against")
    v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                    PhoneSystemVersion.number == ps.published_version)).scalar_one()
    by_ext = {u.extension: key for key, u in Document.model_validate(v.document).users.items()}
    sites = _under(client.site_list(), gdms_site_id)
    if not sites:
        raise AdoptError(f"GDMS has no site {gdms_site_id} in Photon's organization")
    devices = [d for d in client.device_list() if d.get("siteId") in sites]
    now = utcnow()
    matched: List[Dict[str, Any]] = []
    unmatched: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    for d in devices:
        mac = _bare(d.get("mac", ""))
        seen.add(mac)
        line = line_one(client.account_status(mac))
        ext: Optional[str] = None
        reason = ""
        if line is None or not line.get("sipUserId"):
            reason = "line 1 has no account"
        elif line.get("sipServer") != ps.domain_name:
            reason = "line 1 is on another SIP server"
        elif line["sipUserId"] not in by_ext:
            reason = f"extension {line['sipUserId']} is not a user of the published phone system"
        else:
            ext = line["sipUserId"]
        row = db.execute(select(Phone).where(Phone.mac == mac, Phone.state != "removed")).scalar_one_or_none()
        if row is not None and (row.tenant_id != ps.tenant_id or not row.adopted):
            unmatched.append({"mac": mac, "model": d.get("deviceType") or "", "reason": "already taken over by PhotonVox (converted: it is PhotonVox's own phone now)"
                              if row.tenant_id == ps.tenant_id and row.converted_at is not None else "already a phone PhotonVox added, or another organization's"})
            continue
        if row is None:
            row = Phone(tenant_id=ps.tenant_id, phone_system_id=ps.id, mac=mac, adopted=True, state="ready", created_by_label=actor[:320])
            db.add(row)
        row.site_id, row.serial, row.model = site_id, str(d.get("sn") or "")[:40], d.get("deviceType") or ""
        row.user_key, row.extension = (by_ext[ext], ext) if ext else (None, None)
        row.gdms, row.gdms_checked_at = gdms_view(d), now
        if row.gdms["status"] == "online" and row.online_at is None:
            row.online_at = now
        entry = {"mac": mac, "model": row.model, "extension": ext}
        (matched if ext else unmatched).append(entry if ext else {**entry, "reason": reason})
    gone = [p.mac for p in db.execute(select(Phone).where(Phone.tenant_id == ps.tenant_id, Phone.adopted.is_(True),
                                                          Phone.state != "removed")).scalars() if p.mac not in seen]
    if db.execute(select(GdmsSite).where(GdmsSite.connection_id == conn.id, GdmsSite.tenant_id == ps.tenant_id,
                                         GdmsSite.site_id.is_(None))).scalar_one_or_none() is None:
        db.add(GdmsSite(tenant_id=ps.tenant_id, connection_id=conn.id, site_id=None, gdms_site_id=gdms_site_id, name="adopted"))
    server = next((x for x in client.sip_server_list() if x.get("sipServer") == ps.domain_name), None)
    if server is not None and db.get(GdmsSipServer, (ps.id, conn.id)) is None:
        db.add(GdmsSipServer(phone_system_id=ps.id, connection_id=conn.id, tenant_id=ps.tenant_id, gdms_server_id=int(server["id"]),
                             server=ps.domain_name))
    report = {"devices": len(devices), "matched": matched, "unmatched": unmatched, "no_longer_in_gdms": gone}
    db.flush()
    audit.record(db, actor_id=None, actor_label=actor, actor_source="platform", action="phones.adopted", tenant_id=ps.tenant_id,
                 target_type="phone_system", target_id=ps.id, gdms_site=gdms_site_id, matched=len(matched), unmatched=len(unmatched), gone=len(gone))
    return report
