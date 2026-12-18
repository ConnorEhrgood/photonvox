"""The operator's side of phones (`python -m app.manage gdms remove-phone ...`): the same removal the Remove button runs (app/phones/enroll.py), from
the command line, with a dry run that changes nothing. Nothing secret is ever printed: no password, no PIN, no token."""
from __future__ import annotations

import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.document.model import PhoneSystem as Document
from app.engine import service
from app.gdms.client import colon
from app.models import EngineSecret, Enrollment, GdmsSipAccount, Phone, PhoneSystem, PhoneSystemVersion, utcnow
from app.phones import enroll, retire, rules

OPERATOR = "operator (app.manage)"
WAIT_S, LIMIT_S = 5, 900          # how often a waiting removal is looked at again, and how long the command waits for it


def _phone(db: Session, ps: PhoneSystem, mac: str) -> Phone:
    bare = rules.normalize_mac(mac)
    row = db.execute(select(Phone).where(Phone.phone_system_id == ps.id, Phone.mac == (bare or ""), Phone.state != "removed")).scalar_one_or_none() if bare else None
    if row is None:
        raise SystemExit("this organization has no such phone (a MAC like 00:0B:82:ED:16:CF, not removed yet)")
    return row


def plan(db: Session, ps: PhoneSystem, phone: Phone, with_user: bool, connect: service.Connect, no_reset: bool = False, reset_wait_s: int = retire.RESET_WAIT_S,
         elevator: bool = False) -> Dict[str, Any]:
    """What removing the phone (and the user) would do, from what is recorded and what the engine and the document say now; and why not, if not. A safety line that
    was there before PhotonVox (retire.safety_line, the Elevator's adapter converted or not) is refused unless `elevator` (`--elevator`) says it is meant."""
    v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id, PhoneSystemVersion.number == ps.published_version)).scalar_one_or_none()
    doc = Document.model_validate(v.document) if v else None
    others = db.execute(select(Phone.id).where(Phone.phone_system_id == ps.id, Phone.user_key == phone.user_key, Phone.id != phone.id,
                                               Phone.state != "removed")).first() is not None if phone.user_key else False
    refused = rules.removal_refusal(rules.Removal(
        adopted_phone=bool(phone.adopted), state=phone.state, with_user=with_user, created_user=bool(phone.created_user), other_phones=others,
        original_extension=bool(phone.extension and enroll.original_extension(ps, phone.extension)),
        user_in_document=bool(doc is not None and phone.user_key in doc.users),
        user_problem=enroll.user_removal_problem(db, ps, phone, doc) if with_user and phone.created_user else "", can_build=True,        # the operator may
        safety_line=retire.safety_line(phone, doc) and not elevator))
    user = doc.users.get(phone.user_key) if doc is not None and phone.user_key else None
    out: Dict[str, Any] = {"phone": colon(phone.mac), "state": phone.state, "adopted": bool(phone.adopted), "converted": phone.converted_at is not None, "user": {"name": user.name, "extension": user.extension} if user else None,
                           "with_user": with_user, "refused": {"code": refused[1], "detail": refused[2]} if refused else None}
    if refused and refused[1] == "safety_line":
        out["refused"]["detail"] = ("a safety line that was there before PhotonVox (an HT adapter, or a user named for what it is): removing it from GDMS silences it, "
                                    "so it is only done with --elevator, on purpose")
    if refused:
        return out
    leave = retire.leaving(db, ps, phone, with_user, doc)
    why_not = rules.leaving_refusal(leave)
    steps: List[str] = []
    last = db.execute(select(Enrollment).where(Enrollment.phone_id == phone.id, Enrollment.kind == "remove").order_by(Enrollment.created_at.desc())).scalars().first()
    if last is not None and last.state == "failed" and "reset_requested" in (last.steps or []):
        pass                            # a removal that stopped already asked for the reset (its outcome is kept): running again does not ask twice
    elif why_not is not None:
        steps.append(f"NOT reset, password NOT changed: {why_not[2]}")
    elif no_reset:
        steps.append("the phone is NOT reset (--no-reset: an operator's escape; the password still stops working)")
    else:
        steps.append(f"ask GDMS for a factory reset of the phone (task type 2, immediate), then wait up to {reset_wait_s} s for the task to finish "
                     "(an offline phone: looked at once); the removal goes on whatever is seen")
    steps.append("delete the phone in GDMS (already gone counts as done)")
    if with_user and user is not None:
        account = db.execute(select(GdmsSipAccount).where(GdmsSipAccount.phone_system_id == ps.id, GdmsSipAccount.extension == user.extension)).scalar_one_or_none()
        secrets = db.execute(select(EngineSecret.label).where(EngineSecret.phone_system_id == ps.id, EngineSecret.label.in_(
            [f"extension:{user.extension}", f"voicemail:{user.extension}"]))).scalars().all()
        messages = enroll.voicemail_messages(db, ps, user.extension, connect)
        steps += [f"publish a version without {user.name}: extension {user.extension} and its voicemail box leave the engine, and the number is free again",
                  f"delete the GDMS SIP account PhotonVox made for {user.extension}" if account is not None and account.origin == "created" else "no GDMS account of ours to delete",
                  f"drop the stored password and PIN ({len(secrets)} sealed record(s))", "clean the phone's user link and PhotonVox's records"]
        out["voicemail_messages"] = messages if messages is not None else "not readable with this login"
        if messages:
            out["refused"] = {"code": "voicemail_not_empty", "detail": f"the box holds {messages} message(s) the adapter cannot remove"}
    account = db.execute(select(GdmsSipAccount).where(GdmsSipAccount.phone_system_id == ps.id, GdmsSipAccount.extension == (phone.extension or ""))).scalars().first()
    plan_code = rules.with_account(rules.credential_plan(leave), account.origin if account is not None else "")      # what the removal and the card say too
    out["credential"] = {"plan": plan_code, "others": leave.others}
    if plan_code in ("rotate", "shared", "original", "none", "account_not_ours"):
        steps.append({"rotate": f"change extension {phone.extension}'s SIP password to a new random one, in the engine only, whatever it holds now (no compare, cache cleared): GDMS gets it when a new phone is enrolled to the user",
                      "shared": f"leave extension {phone.extension}'s password as it is: {leave.others} other live phone(s) use it (the result says so)",
                      "original": f"leave extension {phone.extension}'s password as it is: it was there before PhotonVox managed the phone system",
                      "account_not_ours": f"leave extension {phone.extension}'s password as it is: GDMS had its account before PhotonVox (the result says so)",
                      "none": "no extension, so no password to change"}[plan_code])
    if plan_code == "rotate":
        steps.append(f"delete the GDMS SIP account PhotonVox made for {phone.extension} (the user is dissociated; a new phone for them gets a fresh account)" if account is not None
                     else f"no GDMS account of ours is recorded for {phone.extension}: GDMS is looked at, and one found is reported (the result says so), not deleted")
    out["would"] = steps
    return out


def remove_phone(db: Session, ps: PhoneSystem, mac: str, with_user: bool, dry_run: bool, client_factory: enroll.ClientFactory, connect: service.Connect,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic, no_reset: bool = False,
                 reset_wait_s: int = retire.RESET_WAIT_S, elevator: bool = False) -> Dict[str, Any]:
    """The removal, step by step, until it is done or stops (then what is left and how to go on). A dry run changes nothing. Like the Remove button it asks GDMS
    for a factory reset of a phone PhotonVox enrolled and changes the password the phone held; `no_reset` (`--no-reset`) is the operator's escape for an emergency
    (the reset is not asked for; the password still stops working) and `reset_wait_s` (`--reset-timeout`) how long the reset is waited for. Neither can be set
    from the web app: they are kept on the enrollment, where the worker finds them if this command stops. A safety line that was there before PhotonVox is only
    removed with `elevator` (`--elevator`, the same word `manage-phones` uses): it is the one removal that silences an emergency line, so it is never an accident."""
    phone = _phone(db, ps, mac)
    with_user = with_user or enroll.stopped_with_user(db, phone)       # a removal with the user that stopped after the user left is finished with the user, as Remove does
    out = plan(db, ps, phone, with_user, connect, no_reset, reset_wait_s, elevator)
    if dry_run or out["refused"]:
        out["dry_run"] = dry_run
        return out
    phone.state = "removing"
    e = Enrollment(tenant_id=phone.tenant_id, phone_id=phone.id, kind="remove", with_user=with_user, requested_by_label=OPERATOR,
                   result={**({"no_reset": True} if no_reset else {}), "reset_wait_s": reset_wait_s})
    db.add(e)
    audit.record(db, actor_id=None, actor_label=OPERATOR, actor_source="platform", action="phone.remove_requested", tenant_id=phone.tenant_id, target_type="phone",
                 target_id=phone.id, mac=phone.mac, with_user=with_user)
    db.commit()
    deadline = clock() + LIMIT_S
    while True:
        state = enroll.run_one(db, e.id, client_factory, connect)
        if state != "queued" or clock() > deadline:
            break
        service.publish_queued(db, connect)         # the removal's publish is waited for: this command is the worker for it
        e = db.get(Enrollment, e.id)
        e.next_try_at = utcnow()
        db.commit()
        sleep(WAIT_S)
    e, phone = db.get(Enrollment, e.id), db.get(Phone, phone.id)
    out.update({"state": e.state, "steps": list(e.steps or []), "phone_state": phone.state, "error": e.error if e.state != "done" else "", "result": retire.words(e.result or {})})
    return out
