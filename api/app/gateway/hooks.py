"""Revocation hooks (docs/A1-PLAN.md §7.2, §8.5): the system signs devices out, in the transaction of the change that ends their right to
call, and marks their phone systems due for their gateway (sync.bump).

| Cause | Called from | Reason |
|---|---|---|
| A person removed, or made inactive | the directory projection (`remove("person")`, `upsert_person`) | `person_removed` |
| A person signed out everywhere (a lost phone, a stolen account: photonid docs/DIRECTORY.md, 6a) | the projection (`upsert_person`, when the moment moves) | `signed_out`; only their own devices, enrolled with a sign-in from before it: their links stay, and so do devices paired with an admin's code |
| A person's access to an organization removed (also a role this build does not know, which is no access) | the projection | `access_removed` |
| An organization removed (no longer entitled, or archived) | the projection | `org_removed`; its waiting pairing codes canceled |
| A user gone from the newly published version | `engine/service._publish` (after_publish) | `user_removed`; their waiting codes canceled |
| The phone system taken off its engine (`manage unpublish`) | `manage` (unpublished; actor `unpublish`) | `user_removed` (every user is gone from the engine); every waiting code canceled |

A link that ends takes every active device of its line with it, paired ones too, as an admin's unlink does (P2); the person's own devices on
lines no longer linked to them are signed out as well. Each line is taken under the same lock enrollments and pairings take
(`line_lock`), so a device enrolled at the same moment is either seen and signed out here, or refused there. Locks are always taken in
one order, as the routes take them: waiting pairing codes (by id), then lines (sorted), then device rows, then the gateway_push row
(sync.bump). Every sign-out and unlink is audited with the system as actor (`directory` or `publish`). A restored (undo) version never
brings a device back: revocation lives on the device's row, not in the document.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Iterable, List, Mapping, Optional, Set, Tuple

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import audit
from app.gateway import sync
from app.models import AppDevice, PairingCode, PhoneSystem, PhoneUserLink, utcnow

Line = Tuple[uuid.UUID, str]          # (phone system, user key)
DIRECTORY = "directory"
PUBLISH = "publish"
UNPUBLISH = "unpublish"         # `manage unpublish` (the operator is in that command's own audit row)


def line_lock(s: Session, phone_system_id: uuid.UUID, user_key: str) -> None:
    """The line's lock until the transaction ends: enrollments, pairings, links and unlinks on one line, and these hooks, take it."""
    s.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"photonvox-line:{phone_system_id}:{user_key}"})


def _active(s: Session, *where: Any) -> List[AppDevice]:
    return list(s.execute(select(AppDevice).where(AppDevice.revoked_at.is_(None), *where).order_by(AppDevice.id).with_for_update()
                          .execution_options(populate_existing=True)).scalars())


def end_lines(s: Session, lines: Iterable[Line], reason: str, actor: str) -> Set[uuid.UUID]:
    """Each line's link removed and every active device on it signed out. Returns the phone systems touched."""
    touched: Set[uuid.UUID] = set()
    for ps_id, user_key in sorted(set(lines), key=lambda x: (str(x[0]), x[1])):
        line_lock(s, ps_id, user_key)
        link = s.get(PhoneUserLink, (ps_id, user_key))
        if link is not None:
            audit.record(s, actor_id=None, actor_label=actor, actor_source=actor, action="phone_user.unlinked", tenant_id=link.tenant_id,
                         target_type="phone_user", target_id=user_key, user_key=user_key, person_id=link.person_id, reason=reason)
            s.delete(link)
        sync.revoke(s, _active(s, AppDevice.phone_system_id == ps_id, AppDevice.user_key == user_key), reason, actor, actor)
        touched.add(ps_id)
    s.flush()
    return touched


def _person_ended(s: Session, person_id: uuid.UUID, reason: str, tenant_id: Optional[uuid.UUID]) -> None:
    scope = [PhoneUserLink.tenant_id == tenant_id] if tenant_id is not None else []
    links = s.execute(select(PhoneUserLink.phone_system_id, PhoneUserLink.user_key).where(PhoneUserLink.person_id == person_id, *scope)).all()
    touched = end_lines(s, [(p, k) for p, k in links], reason, DIRECTORY)
    # Their own devices on lines no longer linked to them (an admin moved the link and something missed them): only theirs, never the line's.
    mine = [AppDevice.person_id == person_id] + ([AppDevice.tenant_id == tenant_id] if tenant_id is not None else [])
    sync.bump_all(s, touched | _own_devices_ended(s, mine, reason))


def _own_devices_ended(s: Session, mine: List[Any], reason: str) -> Set[uuid.UUID]:
    for p, k in sorted(set(s.execute(select(AppDevice.phone_system_id, AppDevice.user_key).where(AppDevice.revoked_at.is_(None), *mine)).all()),
                       key=lambda x: (str(x[0]), x[1])):
        line_lock(s, p, k)                        # the line first, then its rows, as the routes take them
    return sync.revoke(s, _active(s, *mine), reason, DIRECTORY, DIRECTORY)


def person_removed(s: Session, person_id: uuid.UUID) -> None:
    """The person is removed or inactive: their links end everywhere, with every device on those lines, and their own devices."""
    _person_ended(s, person_id, "person_removed", None)


def person_signed_out(s: Session, person_id: uuid.UUID, before: datetime) -> None:
    """The person was signed out everywhere at `before`: their own devices enrolled with a sign-in from before it, browsers and phones alike, are signed out as if they
    had done it themselves. Their links stay, so they enroll again as soon as they have signed in.

    One enrolled with an old sign-in after `before`, while we had not heard of it, goes too: it may be the thief's. One enrolled after signing in anew stays, however late
    we hear of it (a copy that stood still, the first pull of the release that knows the moments): it is somebody's phone, 911 included. A device from before migration 0035
    does not say which sign-in it came from, so there the time it was enrolled counts."""
    sync.bump_all(s, _own_devices_ended(s, [AppDevice.person_id == person_id, func.coalesce(AppDevice.signed_in_at, AppDevice.created_at) < before], "signed_out"))


def access_removed(s: Session, person_id: uuid.UUID, tenant_id: uuid.UUID) -> None:
    """The person's access to one organization is removed: their links there end, with every device on those lines, and their own devices there."""
    _person_ended(s, person_id, "access_removed", tenant_id)


def _cancel_codes(s: Session, codes: Iterable[PairingCode], reason: str, actor: str) -> None:
    now = utcnow()
    for c in codes:
        c.canceled_at = now
        audit.record(s, actor_id=None, actor_label=actor, actor_source=actor, action="pairing_code.canceled", tenant_id=c.tenant_id,
                     target_type="pairing_code", target_id=c.id, user_key=c.user_key, hint=c.hint, reason=reason)


def _waiting(s: Session, *where: Any) -> List[PairingCode]:
    """The waiting codes, locked in id order (as every caller locks them, so two never wait on each other's codes)."""
    return list(s.execute(select(PairingCode).where(PairingCode.used_at.is_(None), PairingCode.canceled_at.is_(None),
                                                    PairingCode.expires_at > utcnow(), *where).order_by(PairingCode.id).with_for_update()
                          .execution_options(populate_existing=True)).scalars())


def org_removed(s: Session, tenant_id: uuid.UUID) -> None:
    """The organization is removed: every link ends, every device is signed out, every waiting pairing code is canceled. Idempotent."""
    # Codes first, then lines, as a pairing (its code's row, then its line) and after_publish take them: the other order could deadlock with
    # a pairing on one of these lines, and the directory pull would be the one rolled back.
    _cancel_codes(s, _waiting(s, PairingCode.tenant_id == tenant_id), "org_removed", DIRECTORY)
    linked = s.execute(select(PhoneUserLink.phone_system_id, PhoneUserLink.user_key).where(PhoneUserLink.tenant_id == tenant_id)).all()
    used = s.execute(select(AppDevice.phone_system_id, AppDevice.user_key).where(AppDevice.tenant_id == tenant_id, AppDevice.revoked_at.is_(None))).all()
    touched = end_lines(s, [(p, k) for p, k in list(linked) + list(used)], "org_removed", DIRECTORY)
    sync.bump_all(s, touched)
    sync.bump_organization(s, tenant_id)          # its snapshot's status too


def unpublished(s: Session, ps: PhoneSystem) -> None:
    """The phone system was taken off its engine: none of its lines exists there any more. Every waiting code is canceled, every link ends
    and every device is signed out, so a later publish brings nobody back without pairing again; the phone system is due (its registry
    empties). In the caller's transaction."""
    _cancel_codes(s, _waiting(s, PairingCode.phone_system_id == ps.id), "user_removed", UNPUBLISH)
    linked = s.execute(select(PhoneUserLink.user_key).where(PhoneUserLink.phone_system_id == ps.id)).scalars().all()
    used = s.execute(select(AppDevice.user_key).where(AppDevice.phone_system_id == ps.id, AppDevice.revoked_at.is_(None))).scalars().all()
    end_lines(s, [(ps.id, k) for k in set(linked) | set(used)], "user_removed", UNPUBLISH)
    sync.bump(s, ps.id)


def after_publish(s: Session, ps: PhoneSystem, users: Mapping[str, Any]) -> None:
    """A version is now published (or the previous one put back): a user no longer in it loses their link, devices and waiting codes; every
    remaining device's site follows its user's; the phone system is due (names, extensions, where calls ring and SIP passwords may have
    changed). In the publish's own transaction."""
    keys = set(users)
    # Codes first: a pairing holds its code's row while it pairs, so once these are locked no device can arrive on a removed user's line.
    _cancel_codes(s, [c for c in _waiting(s, PairingCode.phone_system_id == ps.id) if c.user_key not in keys], "user_removed", PUBLISH)
    linked = s.execute(select(PhoneUserLink.user_key).where(PhoneUserLink.phone_system_id == ps.id)).scalars().all()
    used = s.execute(select(AppDevice.user_key).where(AppDevice.phone_system_id == ps.id, AppDevice.revoked_at.is_(None))).scalars().all()
    end_lines(s, [(ps.id, k) for k in set(linked) | set(used) if k not in keys], "user_removed", PUBLISH)
    for d in _active(s, AppDevice.phone_system_id == ps.id, AppDevice.user_key.in_(keys)):
        site = uuid.UUID(users[d.user_key].site)
        if d.site_id != site:
            d.site_id = site
    sync.bump(s, ps.id)
