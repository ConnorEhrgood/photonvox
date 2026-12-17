"""What a removed phone leaves behind, and what PhotonVox does about it (docs/GDMS.md section 9; Connor, 2026-12-17). CRITICAL module (100% branch
coverage): it asks for a factory reset and it changes a SIP password.

A phone that PhotonVox enrolled and that is removed still holds the extension's SIP password in its own memory. Two things are done about it, and the
removal itself never waits on either of them:

  1. **The credential is killed, always** (the guarantee; `credential`).
     - the phone's enrollment created the user: the user's removal already deletes the extension (a publish) and the GDMS account, so the password dies
       with the extension (`user_removed`; app/phones/enroll.py);
     - the extension stays and no other live phone uses it: a **new random password** is written to the engine (the adapter's compare-and-set, the
       directory cache cleared: phones/convert.py's `_engine_to`) and the extension's stored password is the new one (`rotated`). The old password is the one
       PhotonVox HOLDS (`engine_secret`: every extension it created and every one the operator converted), never read from the engine, so the engine's read function
       (engine/live/gate-ext-password.sql) is not needed for it; without that function the write is made only if the row shows no edit since (passwords.change_untouched);
       only an extension PhotonVox holds no password for is read from the engine (2026-12-17: the removal on extension 207 stopped for want of the function). The new password is
       **not** put into GDMS (Connor, 2026-12-17): it goes there only when a new phone is enrolled to the user (enroll._account heals an account whose
       recorded hash differs from the extension's password, and makes a new one when GDMS has none). There is no phone to wait for (it is leaving) and
       nothing to put back: the order is the device deleted from GDMS first, then the engine. Every step is recorded, and a rotation that has begun is
       always finished (a retry continues it; a phone added in between finds the engine's password in `engine_secret`, which is the new one from the
       moment the engine changed). A rotation has begun once a write may have reached the engine: a refusal that wrote nothing (someone changed or edited
       the password, the extension is not there) drops its record (`_stopped`), so it is never read later as "the engine already holds the new password";
     - after a rotation the user is **dissociated** from GDMS (`account`, the step `gdms_account_removed`): the SIP account PhotonVox created for the extension
       is deleted from GDMS (the only call GDMS has for it: there is no known "unassign"), and PhotonVox's record of it with it, so the removed phone
       cannot end up registered again and the next phone enrolled to the user gets a new account with the password then current. This never blocks the
       removal: GDMS unreachable is tried again like any step; a refusal GDMS will not take back (a message that is not a number included) leaves the account
       and its record (and the result says the old password, which no longer works, is still in it; if someone deletes it by hand as the card asks, the next
       phone finds the record stale and makes a new account: enroll._account); an account that is already gone counts as done. An account GDMS had before
       PhotonVox (`origin` other than `created`), and a shared extension, are never deleted (the second is not rotated either). With no record at all GDMS is
       only looked at: an account found for the extension is not deleted (PhotonVox cannot tell whose it is) but the result says it still holds the old password
       (`unrecorded`);
     - who else is on the extension is asked again right before the password changes (a phone added during the reset wait or the publish makes it `shared`), and a
       phone added in the instant between that look and the engine's write finds the account kept (`in_use`) and brought up to the new password by `account`, so it
       can register. A removal that stopped after the engine changed and is pressed again takes over that outcome (`inherit`): it is never judged again against
       a phone added since;
     - another live phone uses the extension (`shared`), the extension was there before PhotonVox managed the phone system (`original`), or GDMS's account is
       not PhotonVox's (`account_not_ours`): nothing is changed, and the result says so in words. A rotation would interrupt the other phone (and a call it
       places in that moment, 911 included, would be refused), which is not a thing a Remove button does; that is the known limit (docs/GDMS.md section 9).
  2. **The phone is factory reset, best effort** (`reset`): task/add type 2, immediate, asked for BEFORE the device is deleted from GDMS (while it still exists and
     may be online), then a short bounded wait (45 s; an offline phone is looked at once) for evidence that it took effect: the task finished (task/list status 3:
     "The phone was reset") or the phone went offline (a reset restarts it: "requested, not confirmed"). Whatever is seen, the removal goes on: the
     reset is hygiene, the rotation is the guarantee. Whether GDMS applies a reset to a phone that was offline when it was asked for, and whether deleting the
     device cancels a task still waiting for it, are unproven (docs/GDMS.md section 9, with the rehearsal that settles them).

**Only a phone PhotonVox enrolled itself, or took over, is ever touched** (`rules.leaving_refusal`, decided from facts read here, re-checked at each step): not an
adopted phone (Hickory's six desk phones, the elevator's HT801: PhotonVox holds none of their passwords), not one that was never enrolled and never converted, not a
safety line. A phone the operator **converted** (`manage-phones --apply`, `Phone.converted_at`) is PhotonVox's own from then on: its extension's password is sealed
here (`engine_secret`) and its GDMS account is recorded as PhotonVox's, so its removal is reset first and the extension is re-keyed like an enrolled phone's (the
extension is no longer `original` for this: PhotonVox holds its password, `enroll.original_extension`). The removal of any other phone goes on without a reset and
without a new password, and says so. Accidentally wiping or re-keying a live office phone is the worst outcome of a removal.

Never printed, logged or returned: a password, in any form. The sealed copies live in `password_rotation` (the system's own table) and nowhere else readable.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from datetime import timedelta
from typing import Any, Callable, Dict, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, crypto
from app.document.model import PhoneSystem as Document
from app.engine import passwords, service
from app.engine.writer import new_secret
from app.gdms import errors
from app.gdms.client import TASK_FINISHED, GdmsClient
from app.gdms.errors import GdmsError
from app.models import EngineSecret, Enrollment, GdmsConnection, GdmsSipAccount, PasswordRotation, PbxInstance, Phone, PhoneSystem
from app.phones import convert, enroll, rules

log = logging.getLogger("photonvox.phones")

RESET_WAIT_S, RESET_POLL_S = 45, 3          # how long a removal waits for evidence that the reset took effect, and how often it looks
RESET_WAIT_MIN, RESET_WAIT_MAX = 5, 300     # what the operator's --reset-timeout may be (a task's own window is 5 minutes)
Mark = Callable[[str], None]


# ---- what is known about the phone ----

def added(db: Session, phone: Phone) -> bool:
    """Whether PhotonVox itself put this phone in GDMS: an enrollment of kind `add` that got as far as the device (step `device`) and did not find it already
    there (`preexisting`, enroll._preexisting). An add that stopped before the device was added made nothing in GDMS to reset."""
    adds = db.execute(select(Enrollment).where(Enrollment.phone_id == phone.id, Enrollment.kind == "add")).scalars()
    return any("device" in (x.steps or []) and not (x.result or {}).get("preexisting") for x in adds)


def enrolled(db: Session, phone: Phone) -> bool:
    """Whether PhotonVox may treat this phone as its own: it enrolled it (`added`), or the operator's `manage-phones --apply` took it over and PhotonVox now holds its
    extension's password (`Phone.converted_at`, set only by that command, in the transaction that clears `adopted`). A phone adopted from GDMS has neither (`gdms adopt`
    records the phone and no enrollment, and an adopted phone is refused first), and neither has one that is no longer adopted but was never converted (a mark it
    does not carry is never guessed from the password or the account: it stays as it was). Only the two explicit records count."""
    if phone.adopted:
        return False
    return phone.converted_at is not None or added(db, phone)


def others_on(db: Session, ps: PhoneSystem, phone: Phone) -> int:
    """How many other live phones are on this phone's extension. A phone that is itself being removed does not count: two phones on an extension that are both
    removed must not each wait for the other and leave the password as it was."""
    if not phone.extension:
        return 0
    return len(db.execute(select(Phone.id).where(Phone.phone_system_id == ps.id, Phone.extension == phone.extension, Phone.id != phone.id,
                                                 Phone.state.not_in(("removed", "removing")))).all())


def safety_line(phone: Phone, doc: Optional[Document]) -> bool:
    """A safety phone that was there before PhotonVox added anything (adopted, or converted by the operator): the web never removes or resets it, and the operator's
    `remove-phone` only with `--elevator` (rules.kept_safety_line). The model is the one recorded or, failing that, the one GDMS reported."""
    user = doc.users.get(phone.user_key) if (doc is not None and phone.user_key) else None
    return rules.kept_safety_line(user.name if user is not None else "", [phone.model or (phone.gdms or {}).get("model", "")], bool(phone.adopted), phone.converted_at is not None)


def leaving(db: Session, ps: PhoneSystem, phone: Phone, with_user: bool, doc: Optional[Document]) -> rules.Leaving:
    user = doc.users.get(phone.user_key) if doc is not None and phone.user_key else None
    return rules.Leaving(adopted=bool(phone.adopted), enrolled=enrolled(db, phone), safety=rules.is_safety(user.name if user is not None else "", [phone.model or ""]),
                         has_extension=bool(phone.extension), with_user=with_user,
                         original_extension=bool(phone.extension and enroll.original_extension(ps, phone.extension)), others=others_on(db, ps, phone))


def inherit(db: Session, e: Enrollment, phone: Phone) -> None:
    """A removal that stopped is finished by pressing Remove again, which is a new enrollment: it takes over what the earlier one already did about the phone's
    memory (the steps and the recorded outcome), so the reset is never asked for twice and its result is not replaced by "GDMS no longer had the phone"
    (the device was deleted by the earlier try); and a password the earlier one already changed (`rotated`), so the outcome is not judged again against a phone
    added since (which would call an extension "shared" whose password this very removal had already changed, and tell the person to reset a phone by hand for
    nothing). The earlier one's options (the operator's) are not carried: the new request's own are used."""
    if "reset_requested" in (e.steps or []):
        return
    last = db.execute(select(Enrollment).where(Enrollment.phone_id == phone.id, Enrollment.kind == "remove", Enrollment.id != e.id, Enrollment.state == "failed",
                                               Enrollment.steps.contains(["reset_requested"])).order_by(Enrollment.created_at.desc())).scalars().first()
    if last is None:
        return
    steps = [x for x in ("reset_requested", "reset_checked", "device_deleted") if x in (last.steps or [])]
    result = {**(e.result or {}), "reset": (last.result or {}).get("reset") or {}}
    changed = (last.result or {}).get("credential") or {}
    if "credential_done" in (last.steps or []) and changed.get("code") == "rotated":
        steps.append("credential_done")
        result["credential"] = changed
    e.steps = [*(e.steps or []), *steps]
    e.result = result
    db.commit()


def words(result: Dict[str, Any]) -> Dict[str, Dict[str, str]]:
    """A removal's recorded outcome as sentences, for the card and the operator: `reset` and `credential`, each with its code and its text. The GDMS
    account's outcome (`account`) is said in the credential's sentence. A part not recorded (the removal has not got there, or it ended before) is left out."""
    out: Dict[str, Dict[str, str]] = {}
    if result.get("reset"):
        r = result["reset"]
        out["reset"] = {"code": r["code"], "text": rules.reset_words(r["code"], r.get("why", ""))}
    if result.get("credential"):
        c = result["credential"]
        out["credential"] = {"code": c["code"], "text": rules.credential_words(c["code"], int(c.get("others") or 0), (result.get("reset") or {}).get("code", ""),
                                                                               (result.get("account") or {}).get("code", ""))}
    return out


# ---- the factory reset ----

def _device(client: GdmsClient, mac: str) -> Optional[Dict[str, Any]]:
    return next((d for d in client.device_list(mac) if enroll._bare(d.get("mac", "")) == mac), None)


def ask(phone: Phone, client: GdmsClient, leave: rules.Leaving, skip: bool) -> Dict[str, Any]:
    """The reset asked of GDMS (never when the phone must not be touched, or the operator said not to). The answer is the recorded outcome so far: `requested`
    with the task's id, or `not_reset` with why. A GDMS that cannot be reached raises (the removal tries again: the device is deleted next, which needs GDMS too)."""
    refusal = rules.leaving_refusal(leave)
    if refusal is not None:
        return {"code": "not_reset", "why": refusal[1]}
    if skip:
        return {"code": "not_reset", "why": "skipped"}
    row = _device(client, phone.mac)
    if row is None:
        return {"code": "not_reset", "why": "gone"}
    online = row.get("status") == 1
    try:
        task_id = client.factory_reset(phone.mac)
    except GdmsError as err:
        if err.transient:
            raise
        return {"code": "not_reset", "why": "refused", "gdms_code": err.code}
    return {"code": "requested", "why": "unconfirmed" if online else "offline", "phone_online": online, "task_id": task_id}


def watch(client: GdmsClient, phone: Phone, asked: Dict[str, Any], wait_s: int) -> Dict[str, Any]:
    """Looks for evidence that the reset took effect, for at most `wait_s` seconds (an offline phone: once, since nothing can happen until it connects). Never
    raises for what GDMS does not answer: a look that fails is not evidence. Evidence is the task's status (3, finished: `reset`) or the phone leaving GDMS's online
    state (a reset restarts it: still `requested`, with `went_offline`, since that does not prove the reset finished). What was last seen is kept for the rehearsal."""
    out = dict(asked)
    task_id = out.get("task_id")
    online = bool(out.get("phone_online"))
    looks = max(1, wait_s // RESET_POLL_S + 1) if online else 1
    start = client.clock()
    for i in range(looks):
        status: Optional[int] = None
        gone = False
        try:
            with convert._quick(client):
                status = client.task_status(task_id) if task_id is not None else None
                if status != TASK_FINISHED and online:
                    row = _device(client, phone.mac)
                    gone = row is not None and (row.get("status") != 1 or row.get("isSynchronized") == 0)
        except GdmsError:
            pass                                        # not evidence either way
        out["task_status"] = status
        if status == TASK_FINISHED:
            return {**out, "code": "reset", "why": ""}
        if gone:
            return {**out, "why": "restarting", "went_offline": True}
        if i + 1 < looks and client.clock() - start < wait_s:
            client.sleep(RESET_POLL_S)
        elif i + 1 < looks:
            break
    return out


def reset(e: Enrollment, phone: Phone, client: GdmsClient, leave: rules.Leaving, mark: Mark) -> None:
    """The reset's two steps, each recorded when done (the task's id is on the enrollment before the wait begins, so a retry that stopped in the wait looks at
    the same task and never asks twice): `reset_requested`, then `reset_checked`. The removal's result then holds `reset`."""
    done = list(e.steps or [])
    options = dict(e.result or {})
    if "reset_requested" not in done:
        e.result = {**options, "reset": ask(phone, client, leave, bool(options.get("no_reset")))}
        mark("reset_requested")
    if "reset_checked" not in done:
        asked = dict((e.result or {}).get("reset") or {})
        if asked["code"] == "requested":
            wait = int(options.get("reset_wait_s") or RESET_WAIT_S)
            e.result = {**(e.result or {}), "reset": watch(client, phone, asked, max(RESET_WAIT_MIN, min(RESET_WAIT_MAX, wait)))}
        mark("reset_checked")


# ---- the credential ----

def _live_rotation(db: Session, ps: PhoneSystem, extension: str) -> Optional[PasswordRotation]:
    return db.execute(select(PasswordRotation).where(PasswordRotation.phone_system_id == ps.id, PasswordRotation.extension == extension,
                                                     PasswordRotation.purpose == "removal", PasswordRotation.state == "applying")).scalar_one_or_none()


def _after_takeover(db: Session, ps: PhoneSystem, ext: str, e: Enrollment) -> None:
    """A converted phone's removal changes the extension's password again, and the table holds one live rotation per extension: the operator's conversion of it
    (`done`, until `--finalize`) is closed first, its old password forgotten (an undo could never put that password back over a newer one, and the removal is the
    point of no return). A conversion that is not `done` (it cannot be, for a phone that is no longer adopted) stops the removal with its reason."""
    takeover = convert._rotation(db, ps, ext)
    if takeover is None:
        return
    if takeover.state != "done":
        raise enroll.StepFailed("rotation_pending", "An operator's conversion of this extension has not finished. Photon has to finish it or undo it before the phone can be removed.")
    convert.forget_old(db, ps, takeover, (e.requested_by_label or "PhotonVox")[:80], "removal")


SKEW_S = 120        # a retry after a try that may have written may find the row stamped by that very write, by the engine's clock: PhotonVox's may differ from it by this much
TRIED = "engine_tried"     # the rotation's step for "a write may have reached the engine" (a failure that does not say it did not): a retry then allows for its own stamp (SKEW_S),
                            # and a phone added since does not turn the rotation into `shared` (credential)
NOTHING_WRITTEN = ("engine_changed", "engine_edited", "engine_missing")      # what `convert._engine_to` raises only before its write: the engine was looked at, or the statement refused, and nothing changed


def _held(db: Session, ps: PhoneSystem, ext: str) -> Optional[str]:
    """The extension's password as PhotonVox holds it (`engine_secret`, sealed): there for every extension PhotonVox created (a new user's) and every one the operator
    converted. Nothing is read from the engine for it."""
    row = db.get(EngineSecret, (ps.id, f"extension:{ext}"))
    return crypto.unseal(row.sealed) if row is not None else None


def _read_engine(db: Session, ps: PhoneSystem, ext: str, connect: service.Connect) -> str:
    """What the engine holds for an extension PhotonVox holds no password for (a hand-built one the operator did not convert): read through the engine's one function.
    Raises StepFailed saying the true cause when it cannot be read: the function is not installed (a one-time setup by Photon), the extension is not there to be
    read, or the engine did not answer."""
    try:
        eng, _agent = connect(db.get(PbxInstance, ps.instance_id))
        try:
            value = passwords.read(eng, str(ps.domain_uuid), ext)
        finally:
            eng.dispose()
    except passwords.PasswordError as err:
        if err.kind in passwords.NO_FUNCTION:
            raise enroll.StepFailed("engine_setup", f"PhotonVox holds no password for extension {ext}, and the phone system's engine needs a one-time setup by Photon before PhotonVox "
                                    "can read it: without it PhotonVox cannot be sure nobody else changed the password, so it changed nothing. The phone is already "
                                    "removed from GDMS. Ask Photon to do the setup; Remove it again after that.", retry=False) from None
        raise enroll.StepFailed("engine_unreachable", f"The phone system's engine would not give extension {ext}'s password ({err.kind}), so nothing was changed.") from None
    except Exception as err:  # noqa: BLE001 - no connection to the engine at all
        raise enroll.StepFailed("engine_unreachable", f"The phone system's engine did not answer ({type(err).__name__}), so nothing was changed.") from None
    if value is None:
        raise _not_found(ext)
    return value


def _not_found(ext: str) -> enroll.StepFailed:
    return enroll.StepFailed("engine_password", f"PhotonVox cannot find extension {ext} on the phone system's engine (or it is not one PhotonVox manages), so it cannot "
                             "change its password. Ask Photon to look at it; Remove it again after that.", retry=False)


def _changed(ext: str) -> enroll.StepFailed:
    return enroll.StepFailed("engine_changed", f"Someone changed extension {ext}'s password in FusionPBX, so PhotonVox did not change it (it never writes over a change it did "
                             "not make). The phone is already removed from GDMS and nothing else was touched. Ask Photon to look at the extension: Remove it again "
                             "once its password is the one PhotonVox holds.", retry=False)


def _edited(ext: str) -> enroll.StepFailed:
    return enroll.StepFailed("engine_edited", f"Extension {ext}'s record in FusionPBX was changed after PhotonVox set its password (by someone in FusionPBX, or by a change PhotonVox "
                             "itself made, such as an earlier removal or a rename), and the phone system's engine needs a one-time setup by Photon before PhotonVox can read the "
                             "password to check it is still the one it holds, so it changed nothing. The phone is already removed from GDMS. "
                             "Ask Photon to do the setup; Remove it again after that.", retry=False)


def _stopped(db: Session, row: PasswordRotation, tried: bool, definite: bool) -> None:
    """The engine step of a rotation stopped. When it did so before writing anything (`definite`) and no earlier try may have written (`tried`), no rotation has begun: the
    record is dropped (its sealed passwords with it), so that nothing reads it later as "the engine already holds the new password" (a phone added after the refusal
    would be called not shared, and its password changed from under it) and a retry starts fresh (a new start for its edit check). Otherwise a write may have reached the
    engine: the record stays, marked, and the next try finishes it."""
    if definite and not tried:
        db.delete(row)
    elif not tried:
        row.steps = [*(row.steps or []), TRIED]
    db.commit()


def _rotate(db: Session, e: Enrollment, ps: PhoneSystem, phone: Phone, connect: service.Connect, row: Optional[PasswordRotation]) -> None:
    """The extension's password changed to a new random one, in the engine only (see the module's words: GDMS gets the extension's password when a new phone
    is enrolled). The new password is sealed beside the record before the engine is written; the extension's stored password (`engine_secret`) is the new one
    from the moment the engine holds it. Raises StepFailed, saying the cause, when the engine cannot be read or changed.

    The old password is the one PhotonVox holds (`_held`) whenever it holds one: nothing is read from the engine for it, and the change itself is the compare (the
    engine's password must still be that one: convert._engine_to), so an engine without the read function can still finish a removal (a retry of the same rotation
    included). Only an extension PhotonVox holds no password for is read from the engine (`_read_engine`)."""
    ext = phone.extension or ""
    if row is None:
        _after_takeover(db, ps, ext, e)
        held = _held(db, ps, ext)
        row = PasswordRotation(tenant_id=ps.tenant_id, phone_system_id=ps.id, extension=ext, purpose="removal", state="applying", operator=(e.requested_by_label or "PhotonVox")[:80],
                               old_sealed=crypto.seal(held if held is not None else _read_engine(db, ps, ext, connect)), new_sealed=crypto.seal(new_secret("sip")),
                               phones=[phone.mac])
        db.add(row)
        db.commit()                         # both are sealed beside the record before the first write
    old, new = crypto.unseal(row.old_sealed), crypto.unseal(row.new_sealed)
    tried = TRIED in (row.steps or [])
    kept = _held(db, ps, ext)
    # The old password came from PhotonVox's own record (not from the engine): a write that needs no read may stand in for the compare. It accepts a row nobody has
    # edited since the rotation began; after a try that may have written, also that try's own stamp (the engine's clock may differ from ours by SKEW_S).
    since = (row.created_at - timedelta(seconds=SKEW_S if tried else 0)) if kept == old else None
    try:
        convert._engine_to(db, ps, ext, new, old, connect, since)
    except convert.ConvertError as err:
        _stopped(db, row, tried, definite=err.code in NOTHING_WRITTEN)
        if err.code == "engine_changed":
            raise _changed(ext) from None
        if err.code == "engine_edited":
            raise _edited(ext) from None
        if err.code == "engine_missing":
            raise _not_found(ext) from None
        raise enroll.StepFailed(err.code, err.message) from None
    except Exception as err:  # noqa: BLE001 - the agent or the engine did not answer: the password may already be changed, and a retry reads it and goes on
        _stopped(db, row, tried, definite=False)
        raise enroll.StepFailed("engine_unreachable", f"The phone system's engine did not answer while the password was being changed ({type(err).__name__}).") from None
    db.merge(EngineSecret(phone_system_id=ps.id, label=f"extension:{ext}", tenant_id=ps.tenant_id, sealed=row.new_sealed))
    row.steps = [*(row.steps or []), *([] if "engine_changed" in (row.steps or []) else ["engine_changed"])]
    row.state, row.old_sealed, row.new_sealed = "forgotten", "", ""         # the new password is the extension's own (engine_secret); the old one is dead
    db.commit()


def account_origin(db: Session, ps: PhoneSystem, phone: Phone) -> str:
    """Where the GDMS account recorded for the phone's extension came from (`created` by PhotonVox, `existing` before it), or "" when none is recorded: what the
    card's plan needs to say what a removal will do (`rules.with_account`)."""
    row = db.execute(select(GdmsSipAccount.origin).where(GdmsSipAccount.phone_system_id == ps.id, GdmsSipAccount.extension == (phone.extension or ""))).scalars().first()
    return row or ""


def credential(db: Session, e: Enrollment, ps: PhoneSystem, phone: Phone, conn: GdmsConnection, connect: service.Connect,
               leave: rules.Leaving, mark: Mark, who: Dict[str, Any]) -> None:
    """What becomes of the password the phone holds (the module's words), recorded in the removal's result as `credential`; the step is `credential_done`.
    `who`: the audit's actor (actor_id, actor_label, actor_source). Raises what `_rotate` raises."""
    leave = replace(leave, others=others_on(db, ps, phone))      # asked again: a phone added since the removal began (the reset wait, the publish) is on the extension now
    plan = rules.credential_plan(leave)
    live = _live_rotation(db, ps, phone.extension or "") if phone.extension else None
    if plan == "shared" and live is not None:
        plan = "rotate"                         # one that has begun is finished, whoever else is on the extension now: the engine may already hold the new password
                                                # (a refusal that wrote nothing dropped its record, `_stopped`: this is only a rotation a write may have reached)
    if plan == "rotate":
        acct = db.get(GdmsSipAccount, (ps.id, phone.extension or "", conn.id))
        plan = rules.with_account(plan, acct.origin if acct is not None else "")
        if plan == "rotate":
            _rotate(db, e, ps, phone, connect, live)
            plan = "rotated"
            audit.record(db, **who, action="phone.password_changed", tenant_id=phone.tenant_id, target_type="phone", target_id=phone.id, mac=phone.mac,
                         extension=phone.extension)
    e.result = {**(e.result or {}), "credential": {"code": plan, "others": leave.others}}
    mark("credential_done")


# ---- the GDMS account ----

def _delete_account(client: GdmsClient, account_id: int) -> Optional[int]:
    """The GDMS SIP account deleted. None when it is gone (deleted now, or GDMS had no such account: enroll.ACCOUNT_GONE); otherwise the code GDMS refused it with,
    which the removal records and goes on. What may pass (GDMS unreachable, its own errors) raises, and the step is tried again."""
    try:
        code = client.sip_account_delete(account_id)
    except GdmsError as err:
        if err.transient:
            raise
        code = err.code
    if code is None or code in enroll.ACCOUNT_GONE:
        return None
    if errors.transient(code):                  # a batch's own answer for the account (GDMS's service trouble), not an exception: said the same way
        raise GdmsError(code, "GDMS could not delete the account", transient=True)
    return code


def account(db: Session, e: Enrollment, ps: PhoneSystem, phone: Phone, conn: GdmsConnection, client: GdmsClient, connect: service.Connect, mark: Mark) -> None:
    """The user dissociated from the extension's GDMS SIP account after a rotation (the module's words; the step is `gdms_account_removed`), recorded in the
    removal's result as `account`:
      `deleted`    the account PhotonVox made is gone (also: GDMS had none any more), and so is PhotonVox's record of it;
      `none`       GDMS holds no account of ours for the extension (none recorded and none found, or the record is not of one PhotonVox made);
      `unrecorded` no record, but GDMS holds an account for the extension (PhotonVox lost its record: it cannot tell whose it is, so it is not deleted): it holds the
                   old password, and the card says so;
      `in_use`     another phone was added to the extension meanwhile: its enrollment owns the account now, so it is kept, and brought up to the extension's password
                   if that phone's add ran before the rotation (enroll._account: nothing when it already holds it; a refusal GDMS will not take back is recorded as `gdms_code`);
      `kept`       GDMS refused to delete it (`gdms_code`): the account and PhotonVox's record of it stay, and the next phone enrolled to the user brings it up to date
                   (or, if someone deleted the account by hand meanwhile, makes a new one: enroll._account).
    Only after the password was changed (`rotated`): a removal with the user deletes the account itself (enroll._delete_account), and every other outcome never
    touches GDMS's account. Raises what GDMS raises when it may pass."""
    if (e.result or {}).get("credential", {}).get("code") != "rotated":
        return
    ext = phone.extension or ""
    row = db.get(GdmsSipAccount, (ps.id, ext, conn.id))
    if row is None:
        outcome: Dict[str, Any] = {"code": "none" if enroll._find_account(client, ps, ext) is None else "unrecorded"}
    elif row.origin != "created":
        outcome = {"code": "none"}
    elif others_on(db, ps, phone):
        outcome = {"code": "in_use"}
        try:
            enroll._account(db, client, conn, ps, enroll._server(db, client, conn, ps, db.get(PbxInstance, ps.instance_id)), ext, row.display_name, connect)
        except GdmsError as err:
            if err.transient:
                raise
            log.warning("removal %s: GDMS would not bring extension %s's SIP account up to date (code %s)", e.id, phone.extension, err.code)
            outcome["gdms_code"] = err.code         # the removal still ends: the new phone's own account step is what holds the account's password
    else:
        refused = _delete_account(client, row.gdms_account_id)
        if refused is None:
            db.delete(row)
            outcome = {"code": "deleted"}
        else:
            log.warning("removal %s: GDMS would not delete extension %s's SIP account (code %s): it stays, holding the old password", e.id, phone.extension, refused)
            outcome = {"code": "kept", "gdms_code": refused}
    e.result = {**(e.result or {}), "account": outcome}
    mark("gdms_account_removed")
