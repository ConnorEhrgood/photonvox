"""What a removed phone leaves behind, and what PhotonVox does about it (docs/GDMS.md section 9; Connor, 2026-12-17). CRITICAL module (100% branch
coverage): it asks for a factory reset and it changes a SIP password.

A phone that PhotonVox enrolled and that is removed still holds the extension's SIP password in its own memory. Two things are done about it, and the
removal itself never waits on either of them:

  1. **The credential is killed, always** (the guarantee; `credential`).
     - the phone's enrollment created the user: the user's removal already deletes the extension (a publish) and the GDMS account, so the password dies
       with the extension (`user_removed`; app/phones/enroll.py);
     - the extension stays and no other live phone uses it: a **new random password** is written to the engine **whatever it holds now** (Connor, 2026-12-18: no
       read of the old password and no compare, so the engine's read function, engine/live/gate-ext-password.sql, is not needed, and a password someone set by hand is
       replaced too; passwords.set_password, the directory cache cleared) and the extension's stored password is the new one (`rotated`). The point of a removal is that
       the removed phone's credential stops working: a refusal would leave it working, and the old password is meant to die. The new
       password is **not** put into GDMS (Connor, 2026-12-17): it goes there only when a new phone is enrolled to the user (enroll._account heals an account whose
       recorded hash differs from the extension's password, and makes a new one when GDMS has none). There is no phone to wait for (it is leaving) and
       nothing to put back: the order is the device deleted from GDMS first, then the engine. Every step is recorded, and a rotation that has begun is
       always finished (a retry writes the same sealed new password again, which is harmless; a phone added in between finds the engine's password in `engine_secret`,
       which is the new one from the moment the engine changed). A rotation has begun once a write may have reached the engine. A try that certainly wrote nothing (an extension the engine does
       not have, no connection to it, a write it refused: the transaction never committed) leaves no record (`_rotate`; one an earlier try made stays), so it is never read
       later as "the engine already holds the new password" (which would make a second phone added for the same extension look unshared);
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
  2. **The phone is factory reset, best effort, and the device is not deleted while the reset is under way** (`reset`; Connor, 2026-12-20, after the first real
     observation: docs/GDMS.md section 9): **its line 1 is cleared in GDMS first** (`line_cleared`, `clear_line`; Connor, 2026-12-21, proven on a real phone: the reset task
     is immediate, and a phone that restarts blank while GDMS still holds its line fetches the old account again; with the line cleared first it comes back with none; a refusal
     does not block the removal, the result says the phone may come back with its old account), then the order of a removal is the reset asked for (task/add type 2, immediate; `request`), the credential killed at once
     (above: it no longer waits for anything), the reset **waited for** (`wait`: task/list until status 3, "finished"; or another end state; or the task's own
     five-minute window has passed; or the operator's `--reset-timeout`, 5 to 330 s, default 330), and only then the device deleted in GDMS and the GDMS account
     PhotonVox made deleted. Deleting the device first (the old order, after a wait of 45 s) most likely orphaned the running task: the first real reset read status 4 and
     the phone was not wiped. A phone that was offline when it was asked is waited for the same way (a phone that comes back inside the window may take the reset: Connor's
     hypothesis, which the statuses recorded in `reset.statuses` will settle); the operator's `--no-wait` skips that wait for a phone that is offline. The wait never
     blocks the removal for ever and never fails it: whatever it ends on, the removal goes on and says so in words (`rules.reset_words`): "(GDMS confirmed)" only for status 3.
     The password is the guarantee, the reset is hygiene. The wait is measured from the **recorded** request time (`reset.requested_at`), so a worker that restarts
     goes on where it was and never asks twice; its enrollment's lease is renewed at every look (enroll.run_one).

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
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import audit, crypto
from app.document.model import PhoneSystem as Document
from app.engine import passwords, service
from app.engine.writer import new_secret
from app.gdms import errors
from app.gdms.client import TASK_FINISHED, GdmsClient
from app.gdms.errors import GdmsError
from app.models import EngineSecret, Enrollment, GdmsConnection, GdmsSipAccount, PasswordRotation, PbxInstance, Phone, PhoneSystem, utcnow
from app.phones import convert, enroll, rules
from app.phones.provider import GRANDSTREAM

log = logging.getLogger("photonvox.phones")

RESET_WINDOW_S, RESET_GRACE_S = 300, 15     # a task's own window (the real ones were 5 minutes: endTime - startTime), and the one look after it that a late status may need
RESET_WAIT_S = 330                          # the longest a removal waits for the reset by default: the window, the last look and some slack
RESET_WAIT_MIN, RESET_WAIT_MAX = 5, 330     # what the operator's --reset-timeout may be
RESET_UNTRACKED_S = 45                      # GDMS gave no task id: nothing to follow but the phone, which is looked at for this long
RESET_POLL_FAST_S, RESET_POLL_S, RESET_FAST_FOR_S = 3, 10, 30       # how often a reset is looked at: every 3 s for the first 30 s (a finished one is seen soon), then every 10 s
RESET_LOOKS_MAX = RESET_WAIT_MAX // RESET_POLL_FAST_S + 2           # a wait never goes on past this many looks, whatever the clock says
RUNNING = (0, 1, 2)                         # task/list statuses that mean "not over yet" (2 was seen for a running reset; 0 and 1 are not known and are read as waiting)
STATUS_LOG_MAX = 60                         # entries kept in `reset.statuses`
DEVICE_WORDS = {1: "online", 0: "offline", -1: "abnormal"}
REFUSED = ("not_allowed", "not_installed", "ProgrammingError", "DataError")   # what the engine's own refusal of the write is called (passwords._kind): not "did not answer"
NO_SUCH_DEVICE = (30000, 30014, 50025)      # GDMS's answers that mean it has no such device (as enroll's device delete reads them): nothing to clear, nothing to reset
Mark = Callable[[str], None]
Save = Callable[[Dict[str, Any]], None]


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


def _stale(r: Dict[str, Any], client: GdmsClient) -> bool:
    """Whether a recorded reset request is too old to be waited for again: it was asked for more than its window and the one look after it ago (by the client's clock, which
    `ask` recorded it with), so GDMS's task is over, and what it says of that task (a finished one included) is not about the phone as it is now. A record without a time is
    stale (it can be measured against nothing)."""
    at = _number(r.get("requested_at"))
    return at is None or client.clock() - at >= int(r.get("window_s") or RESET_WINDOW_S) + RESET_GRACE_S


def inherit(db: Session, e: Enrollment, phone: Phone, client: GdmsClient) -> None:
    """A removal that stopped is finished by pressing Remove again, which is a new enrollment: it takes over what the earlier one already did about the phone's
    memory (the steps and the recorded outcome), so the reset is never asked for twice and its result is not replaced by "GDMS no longer had the phone"
    (the device was deleted by the earlier try); and a password the earlier one already changed (`rotated`), so the outcome is not judged again against a phone
    added since (which would call an extension "shared" whose password this very removal had already changed, and tell the person to reset a phone by hand for
    nothing). The earlier one's options (the operator's) are not carried: the new request's own are used.
    **A line that was cleared (`line_cleared`, outcome `cleared`) is always carried**: the earlier try took the account off the phone's line in GDMS, which nothing puts
    back, so it is not asked again (a refusal, `not_cleared`, is not carried: pressing Remove again is a new try at it).
    **A reset that was asked for and not waited out, and whose window has passed, is not carried** (it was asked for hours ago, say, and the removal stopped before the
    device was deleted: the phone has since registered again from GDMS, and the old task's status, even a 3, says nothing about it): this removal asks for a fresh one,
    which is waited for like any other. One whose wait was finished, or whose device was deleted (no new reset can be asked for then), is always carried."""
    if "reset_requested" in (e.steps or []) or "line_cleared" in (e.steps or []):
        return
    last = db.execute(select(Enrollment).where(Enrollment.phone_id == phone.id, Enrollment.kind == "remove", Enrollment.id != e.id, Enrollment.state == "failed",
                                               or_(Enrollment.steps.contains(["reset_requested"]), Enrollment.steps.contains(["line_cleared"])))
                      .order_by(Enrollment.created_at.desc())).scalars().first()
    if last is None:
        return
    before = last.steps or []
    steps: List[str] = []
    result = dict(e.result or {})
    if "reset_requested" in before:
        earlier = (last.result or {}).get("reset") or {}
        over = "reset_checked" in before or "device_deleted" in before
        steps = [x for x in ("reset_requested", "reset_checked", "device_deleted") if x in before]
        result["reset"] = earlier
        if not over and earlier.get("code") == "requested" and _stale(earlier, client):
            steps, result = [], {k: v for k, v in result.items() if k != "reset"}
    line = (last.result or {}).get("line") or {}
    if "line_cleared" in before and line.get("code") == "cleared":
        steps.insert(0, "line_cleared")
        result["line"] = line
    changed = (last.result or {}).get("credential") or {}
    if "credential_done" in before and changed.get("code") == "rotated":
        steps.append("credential_done")
        result["credential"] = changed
    e.steps = [*(e.steps or []), *steps]
    e.result = result
    db.commit()


def words(result: Dict[str, Any]) -> Dict[str, Dict[str, str]]:
    """A removal's recorded outcome as sentences, for the card and the operator: `reset`, `credential` and `line`, each with its code and its text. The GDMS
    account's outcome (`account`) is said in the credential's sentence. A part not recorded (the removal has not got there, or it ended before) is left out."""
    out: Dict[str, Dict[str, str]] = {}
    if result.get("reset"):
        r = result["reset"]
        c = result.get("credential") or {}
        changed = c.get("code") in ("rotated", "user_removed") if c else None       # whether the password was changed (None: not decided yet), for what the reset's words add
        out["reset"] = {"code": r["code"], "text": rules.reset_words(r["code"], r.get("why", ""), r.get("task_status"), r.get("ended", ""), changed, (result.get("line") or {}).get("code", ""))}
    if result.get("credential"):
        c = result["credential"]
        out["credential"] = {"code": c["code"], "text": rules.credential_words(c["code"], int(c.get("others") or 0), (result.get("reset") or {}).get("code", ""),
                                                                               (result.get("account") or {}).get("code", ""), (result.get("line") or {}).get("code", ""))}
    if result.get("line"):
        li = result["line"]
        c = result.get("credential") or {}
        out["line"] = {"code": li["code"], "text": rules.line_words(li["code"], li.get("why", ""), c.get("code") in ("rotated", "user_removed") if c else None)}
    return out


def log_of(result: Dict[str, Any]) -> Dict[str, Any]:
    """What a removal recorded of its reset, for the operator's answer and the rehearsal (docs/GDMS.md section 9): the code and why, the task's id and last status, how the wait
    ended, the seconds waited and the window, and the log of every status seen (`statuses`: seconds since the request, the task's status, the device's). Nothing secret is
    in it. Empty when no reset was recorded."""
    r = result.get("reset") or {}
    keys = ("code", "why", "task_id", "task_status", "ended", "waited_s", "window_s", "phone_online", "waiting", "statuses")
    return {k: r[k] for k in keys if k in r}


# ---- the factory reset ----

def _device(client: GdmsClient, mac: str) -> Optional[Dict[str, Any]]:
    return next((d for d in client.device_list(mac) if enroll._bare(d.get("mac", "")) == mac), None)


def ask(phone: Phone, client: GdmsClient, leave: rules.Leaving, skip: bool) -> Dict[str, Any]:
    """The reset asked of GDMS (never when the phone must not be touched, or the operator said not to). The answer is the recorded outcome so far: `requested`
    with the task's id, the time it was asked (`requested_at`, the client's clock, which `watch` measures from, and `requested_at_utc` for the page's elapsed time),
    the task's window and an empty log of the statuses seen (`statuses`), or `not_reset` with why. A GDMS that cannot be reached raises (the removal tries again: the
    device is deleted later, which needs GDMS too)."""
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
    return {"code": "requested", "why": "unconfirmed" if online else "offline", "phone_online": online, "task_id": task_id, "waiting": True, "window_s": RESET_WINDOW_S,
            "requested_at": client.clock(), "requested_at_utc": utcnow().isoformat(), "statuses": []}


def _number(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def clamp(wait_s: Any) -> int:
    """How long the removal may wait for the reset: what was asked (the operator's `--reset-timeout`), kept within the allowed range; the default when none was."""
    return max(RESET_WAIT_MIN, min(RESET_WAIT_MAX, _number(wait_s) or RESET_WAIT_S))


def _poll_s(elapsed: float) -> int:
    return RESET_POLL_FAST_S if elapsed < RESET_FAST_FOR_S else RESET_POLL_S


def _window(row: Dict[str, Any], default: int) -> int:
    """The task's own window in seconds, from its row's start and end (milliseconds); the default when the row does not give both."""
    start, end = _number(row.get("startTime")), _number(row.get("endTime"))
    return (end - start) // 1000 if start is not None and end is not None and end > start else default


def watch(client: GdmsClient, phone: Phone, state: Dict[str, Any], cap_s: int, skip_offline: bool, save: Save, renew: Callable[[], None],
          slice_s: Optional[float] = None) -> Dict[str, Any]:
    """Waits for the reset to finish, measured from the time it was asked (`state["requested_at"]`: a wait that resumes after a restart goes on where it was), and returns
    the outcome. **The device is deleted only after this returns** (docs/GDMS.md section 9), so it is never deleted while the task reads "not over yet" inside its
    window unless the wait itself is over. It ends on, in this order (`ended`):
      `finished`  task/list says 3: the only word that makes the result `reset`;
      `status`    any other status that is not "not over yet" (`RUNNING`: 0, 1, 2): 4 and the rest, the task is over and GDMS did not say it finished;
      `device_gone`  GDMS no longer has the phone's device (someone deleted it by hand): the task cannot go on without it;
      `restarting`  GDMS gave no task id, so there is nothing to read, and the phone left GDMS's online state (a reset restarts it): not proof that it finished;
      `skipped`   the operator's --no-wait, for a phone that was offline when it was asked (one look, then on);
      `untracked` no task id and nothing seen for RESET_UNTRACKED_S; `window` the task's own window has passed (and the one look after it: RESET_GRACE_S);
      `timeout`   the operator's own limit came first (or the looks ran out).
    A look that fails is not evidence either way (the next one is made). Every look that changes what is seen (the task's status, the device's) is `save`d with the
    seconds since the request in `statuses` (a small log, kept for the rehearsal: docs/GDMS.md section 9), and the lease is `renew`ed at every look.
    `slice_s`: the worker's way of not holding its one thread for minutes: after that many seconds in this call the wait is left (`enroll.Waiting`) and taken up again a
    few seconds later from the recorded request time; the API's request and the operator's command pass none and wait it out."""
    out = dict(state)
    task_id = out.get("task_id")
    online_then = bool(out.get("phone_online"))
    if "requested_at" not in out:                       # a result written before the wait had a clock: it waits from now
        out["requested_at"] = client.clock()
    start = float(out["requested_at"])
    window = int(out.get("window_s") or RESET_WINDOW_S)
    log = list(out.get("statuses") or [])
    task: Optional[int] = log[-1]["task"] if log else None
    device: Optional[str] = log[-1]["device"] if log else None
    restarted = bool(out.get("went_offline"))
    ended, elapsed, began = "timeout", 0.0, client.clock()
    for _ in range(RESET_LOOKS_MAX):
        elapsed = max(0.0, client.clock() - start)
        looked = False
        if task_id is not None:
            try:
                with convert._quick(client):
                    row = client.task_row(task_id)
                task, looked = _number(row.get("status")) if row else None, True
                window = _window(row, window) if row else window
            except GdmsError:
                pass
        if task != TASK_FINISHED:
            try:
                with convert._quick(client):
                    dev = _device(client, phone.mac)
                device, looked = "missing" if dev is None else DEVICE_WORDS.get(dev.get("status"), "unknown"), True
                restarted = restarted or bool(task_id is None and online_then and dev is not None and (dev.get("status") != 1 or dev.get("isSynchronized") == 0))
            except GdmsError:
                pass
        if looked and (not log or (log[-1]["task"], log[-1]["device"]) != (task, device)):
            log = [*log, {"t": int(elapsed), "task": task, "device": device}][-STATUS_LOG_MAX:]
            out.update(statuses=log, task_status=task, window_s=window)
            save(out)
        limit = min(cap_s, window + RESET_GRACE_S) if task_id is not None else min(cap_s, RESET_UNTRACKED_S)
        if task == TASK_FINISHED:
            ended = "finished"
        elif task is not None and task not in RUNNING:
            ended = "status"
        elif device == "missing":
            ended = "device_gone"
        elif restarted:
            ended = "restarting"
        elif skip_offline and not online_then:
            ended = "skipped"
        elif elapsed >= limit:
            ended = "untracked" if task_id is None else "window" if elapsed >= window else "timeout"
        elif slice_s is not None and client.clock() - began >= slice_s:
            raise enroll.Waiting()
        else:
            renew()
            client.sleep(_poll_s(elapsed))
            continue
        break
    out.update(waiting=False, ended=ended, waited_s=int(elapsed), task_status=task, window_s=window, statuses=log)
    if restarted:
        out["went_offline"] = True
    if ended == "restarting":
        out["why"] = "restarting"
    if ended == "finished":
        out.update(code="reset", why="")
    return out


def clear_line(e: Enrollment, phone: Phone, client: GdmsClient, leave: rules.Leaving, mark: Mark) -> None:
    """The removal's first step, `line_cleared` (docs/GDMS.md section 9; Connor, 2026-12-21): **for a phone PhotonVox may reset** (the same conditions as `ask`: not adopted,
    enrolled or converted, not a safety line, and the operator did not say `--no-reset`), the account is taken off the device's line 1 in GDMS (`GdmsClient.unassign_line`)
    **before** the reset is asked for. The reset task is immediate, and a phone that restarts blank while GDMS still holds its line fetches the account again; with the line
    cleared first it comes back with no account (seen on a real phone). It only detaches this one device's line: the account, and any other phone on the extension, are untouched,
    so it applies to a shared extension too. Any other phone is not touched at all: nothing is called and no step is recorded.
    The outcome is recorded in the result as `line`: `cleared` (also `why` `gone` when GDMS has no such device: nothing to clear), or `not_cleared` with `gdms_code` when GDMS
    refused (the removal goes on exactly as without it: the password is the guarantee, and the words say the phone may come back with its old account). GDMS unreachable, or its
    own service errors, raise (`GdmsError`): nothing irreversible was done, so the removal is tried again."""
    if rules.leaving_refusal(leave) is not None or (e.result or {}).get("no_reset"):
        return
    outcome: Dict[str, Any] = {"code": "cleared"}
    try:
        client.unassign_line(phone.mac)
    except GdmsError as err:
        if err.transient:
            raise
        if err.code in NO_SUCH_DEVICE:
            outcome["why"] = "gone"
        else:
            log.warning("removal %s: GDMS would not clear line 1 of a phone (code %s): the removal goes on", e.id, err.code)
            outcome = {"code": "not_cleared", "gdms_code": err.code}
    e.result = {**(e.result or {}), "line": outcome}
    mark("line_cleared")


def request(e: Enrollment, phone: Phone, client: GdmsClient, leave: rules.Leaving, mark: Mark) -> None:
    """The reset's first step, `reset_requested`: asked of GDMS before anything else is done to the phone, and recorded at once with the task's id and the time (a retry, or a
    worker that takes the removal over, reads them: it never asks twice). The removal's result then holds `reset`."""
    options = dict(e.result or {})
    e.result = {**options, "reset": ask(phone, client, leave, bool(options.get("no_reset")))}
    mark("reset_requested")


def wait(db: Session, e: Enrollment, phone: Phone, client: GdmsClient, mark: Mark, renew: Callable[[], None], slice_s: Optional[float] = None) -> None:
    """The reset's second step, `reset_checked`: waits for it (`watch`) when one was asked, saving what it sees as it goes (so the page shows it, and a restart
    resumes from it), and records the outcome. The device is deleted after this, never before."""
    options = dict(e.result or {})
    asked = dict(options.get("reset") or {})
    if asked.get("code") == "requested":
        def save(state: Dict[str, Any]) -> None:
            e.result = {**(e.result or {}), "reset": dict(state)}
            db.commit()                         # at once: the page reads it, and so does a run that resumes after a restart
        e.result = {**(e.result or {}), "reset": watch(client, phone, asked, clamp(options.get("reset_wait_s")), bool(options.get("no_wait")), save, renew, slice_s)}
    mark("reset_checked")


def progress(e: Enrollment) -> Optional[Dict[str, Any]]:
    """What the Phones page shows while a removal waits for the reset (`enrollment.progress`), or None when it is not waiting: the reset was asked and not yet
    waited out. `up_to_s` is the longest the wait can take, `password_changed` whether the credential is already dead (said only when it is true), `task_status` the
    last status read."""
    r = (e.result or {}).get("reset") or {}
    steps = e.steps or []
    if e.kind != "remove" or e.state != "queued" or "reset_requested" not in steps or "reset_checked" in steps or r.get("code") != "requested":
        return None
    changed = "credential_done" in steps and (e.result or {}).get("credential", {}).get("code") in ("rotated", "user_removed")
    return {"stage": "resetting", "requested_at": r.get("requested_at_utc"), "up_to_s": min(clamp((e.result or {}).get("reset_wait_s")), int(r.get("window_s") or RESET_WINDOW_S)),
            "password_changed": changed, "task_status": r.get("task_status"), "phone_online": bool(r.get("phone_online"))}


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


def _not_found(ext: str) -> enroll.StepFailed:
    return enroll.StepFailed("engine_password", f"PhotonVox cannot find extension {ext} on the phone system's engine (or it is not one PhotonVox manages), so it cannot "
                             "change its password. Ask Photon to look at it; Remove it again after that.", retry=False)


def _rotate(db: Session, e: Enrollment, ps: PhoneSystem, phone: Phone, connect: service.Connect, row: Optional[PasswordRotation]) -> None:
    """The extension's password set to a new random one, in the engine only (see the module's words: GDMS gets the extension's password when a new phone is
    enrolled). **Unconditional** (Connor, 2026-12-18): whatever the engine holds is replaced, with no read and no compare, so it needs no function on the engine and no
    old value, and a password someone set by hand is replaced too (PhotonVox then holds the new one). The point of a removal is that the removed phone's password stops
    working; a refusal would leave it working. The new password is sealed beside the record before the engine is written; the extension's stored password
    (`engine_secret`) is the new one from the moment the engine holds it. A retry after a write that may have reached the engine writes the same sealed password again
    (the same value: harmless). Raises StepFailed, saying the cause, when the extension is not on the engine or the engine did not answer."""
    ext = phone.extension or ""
    fresh = row is None                     # no earlier try: no write of this removal can have reached the engine yet
    if row is None:
        _after_takeover(db, ps, ext, e)
    try:
        eng, agent = connect(db.get(PbxInstance, ps.instance_id))
    except Exception as err:  # noqa: BLE001 - no connection to the engine at all: nothing was written, and no record is made for it
        raise _unreachable(type(err).__name__) from None
    if row is None:
        row = PasswordRotation(tenant_id=ps.tenant_id, phone_system_id=ps.id, extension=ext, purpose="removal", state="applying", operator=(e.requested_by_label or "PhotonVox")[:80],
                               old_sealed="", new_sealed=crypto.seal(new_secret("sip")), phones=[phone.mac])      # (no old password: it is not read and not kept)
        db.add(row)
        db.commit()                         # sealed beside the record before the first write
    try:
        try:
            entry = passwords.set_password(eng, str(ps.domain_uuid), ext, crypto.unseal(row.new_sealed))
        finally:
            eng.dispose()
        agent.clear_cache([entry])
    except passwords.PasswordError as err:
        if err.kind == "missing" or (fresh and not err.sent):
            db.delete(row)                  # nothing was written (and no earlier try did): no record is left to be read later as "the engine already holds the new password"
            db.commit()
        if err.kind == "missing":
            raise _not_found(ext) from None
        if err.kind in REFUSED:
            raise _refused(ext, err.kind) from None
        raise _unreachable(err.kind) from None
    except Exception as err:  # noqa: BLE001 - the agent did not answer: the password is already changed, and a retry writes the same one again
        raise _unreachable(type(err).__name__) from None
    db.merge(EngineSecret(phone_system_id=ps.id, label=f"extension:{ext}", tenant_id=ps.tenant_id, sealed=row.new_sealed))
    row.steps = [*(row.steps or []), "engine_changed"]
    row.state, row.old_sealed, row.new_sealed = "forgotten", "", ""         # the new password is the extension's own (engine_secret); there is no old one to keep
    db.commit()


def _unreachable(kind: str) -> enroll.StepFailed:
    return enroll.StepFailed("engine_unreachable", f"The phone system's engine did not answer while the password was being changed ({kind}).")


def _refused(ext: str, kind: str) -> enroll.StepFailed:
    """The engine answered and would not take the change (the login may not update the extension, or the statement itself failed): trying again does not help."""
    return enroll.StepFailed("engine_refused", f"The phone system's engine would not change extension {ext}'s password ({kind}). Ask Photon to look at it; Remove it again "
                             "after that.", retry=False)


def account_origin(db: Session, ps: PhoneSystem, phone: Phone) -> str:
    """Where the GDMS account recorded for the phone's extension came from (`created` by PhotonVox, `existing` before it), or "" when none is recorded: what the
    card's plan needs to say what a removal will do (`rules.with_account`). A phone GDMS never held has none to think of (as `credential` with no `conn`)."""
    if phone.vendor != GRANDSTREAM:
        return ""
    row = db.execute(select(GdmsSipAccount.origin).where(GdmsSipAccount.phone_system_id == ps.id, GdmsSipAccount.extension == (phone.extension or ""))).scalars().first()
    return row or ""


def credential(db: Session, e: Enrollment, ps: PhoneSystem, phone: Phone, conn: Optional[GdmsConnection], connect: service.Connect,
               leave: rules.Leaving, mark: Mark, who: Dict[str, Any]) -> None:
    """What becomes of the password the phone holds (the module's words), recorded in the removal's result as `credential`; the step is `credential_done`.
    `who`: the audit's actor (actor_id, actor_label, actor_source). `conn`: None for a phone GDMS never held (a Yealink: app/phones/yealink.py), whose extension
    has no GDMS account to think of. Raises what `_rotate` raises."""
    leave = replace(leave, others=others_on(db, ps, phone))      # asked again: a phone added since the removal began (the reset wait, the publish) is on the extension now
    plan = rules.credential_plan(leave)
    live = _live_rotation(db, ps, phone.extension or "") if phone.extension else None
    if plan == "shared" and live is not None:
        plan = "rotate"                         # one that has begun is finished, whoever else is on the extension now: the engine may already hold the new password
                                                # (a try that wrote nothing left no record, `_rotate`: this is only a rotation a write may have reached)
    if plan == "rotate":
        acct = db.get(GdmsSipAccount, (ps.id, phone.extension or "", conn.id)) if conn is not None else None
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
