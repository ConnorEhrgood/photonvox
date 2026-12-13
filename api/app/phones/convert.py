"""Taking over a hand-built extension's SIP password, one extension at a time (docs/ENGINE.md, "Hickory fully managed", stage 2; decision 35).
CRITICAL module (100% branch coverage): it holds and changes SIP passwords.

Hickory's ten extensions were built by hand: PhotonVox does not hold their passwords, and their phones are "adopted" (read only). To manage one
(reassign it, replace its phone, rotate it), PhotonVox takes ownership of its password by a **controlled rotation**, only because an operator ran
`manage gdms manage-phones <organization> --extension N --apply`: never automatically, one extension per run.

  1. **Checks**, each a plain yes or no, that stop the run before anything changes: the phone system was taken over and is published; the extension is a
     hand-built one of its users; it is not a safety phone (the Elevator's HT801) unless the operator said so; exactly one live phone is on it, adopted from
     GDMS, online; GDMS has its account on the phone system's server; the engine's password can be read (the gate script is applied); vox-agent answers
     and can clear the cache; nobody is on a call on it; the phone is registered now; no publish and no other rotation is under way.
  2. The new password is made (24 random letters and digits) and **both** are sealed beside the record before anything is written: the old so that an
     undo can put it back exactly, the new so that a run that stopped can go on.
  3. **The engine changes first, then GDMS.** The extension's `password` is set to the new one only if it still holds the old one, and its directory
     cache entry is cleared (registrations that exist stay valid until they expire, so the phone keeps working while it is told); then GDMS's account is
     edited, which GDMS pushes to the phone. Why this order, and what is unproven about GDMS, is in docs/ENGINE.md.
  4. **Verified, within a bound** (`wait_s`, 180 s): the phone is online and its configuration synchronized in GDMS, its line 1 is Up, and a **fresh**
     registration was seen on the engine (the time left on the extension's Grandstream registration rose by more than the clock explains between two looks:
     a re-registration, which can only have succeeded with the new password; an old registration still counting down is never taken for success). With
     `--reboot`, a GDMS reboot task is asked for once, halfway, if the phone has not come back by then.
  5. **Not back in time, or anything fails after the engine changed: the old password is put back automatically, GDMS first, then the engine**, and the run
     says so (exit 1). A run that stopped part way is continued by `--apply` again or put back by `--undo`: every step reads what is there and does what is left.
  6. **Done:** the new password is sealed as the extension's `engine_secret` (the way PhotonVox keeps every password it generated), GDMS's account is recorded as
     PhotonVox's (`origin` created, with the hash of the new password), and the phone is no longer "adopted": remove, reassign and replace work through the normal
     flow. `--undo` puts the old password back everywhere and the phone back to "adopted"; `--finalize` forgets the old password (a done rotation only).

Never printed or logged: a password, in any form but its length. The engine's own function (app/engine/passwords.py) reads it and every error is cut to its
kind there. The drift check never sees the column (the read-only login cannot read it, and the manifest hashes no secret).
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app import audit, crypto
from app.document.model import PhoneSystem as Document
from app.engine import passwords, service
from app.engine.writer import new_secret
from app.gdms import credentials
from app.gdms.client import GdmsClient
from app.gdms.errors import GdmsError
from app.models import EngineSecret, GdmsConnection, GdmsSipAccount, GdmsSipServer, PasswordRotation, PbxInstance, Phone, PhoneSystem, PhoneSystemVersion
from app.phones import enroll

OPERATOR = "operator (app.manage)"
WAIT_S, POLL_S = 180, 5            # the bound the phone has to come back in, and how often it is looked at
RISE_S = 5                          # a registration's time left rose by more than the clock explains plus this: it registered again
SAFETY_NAME = re.compile(r"\b(elevator|alarm|fire|panic|life.?safety)\b", re.I)
Sleep = Callable[[float], None]
Clock = Callable[[], float]


class ConvertError(Exception):
    """The run cannot go on, said plainly (never holds a password)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class Check:
    what: str
    ok: bool
    detail: str = ""

    def view(self) -> Dict[str, Any]:
        return {"what": self.what, "ok": self.ok, **({"detail": self.detail} if self.detail else {})}


@dataclass
class Facts:
    """What a run reads before it decides (read only)."""
    extension: str
    user_name: str = ""
    phones: List[Phone] = field(default_factory=list)
    account: Dict[str, Any] = field(default_factory=dict)
    server_id: int = 0
    checks: List[Check] = field(default_factory=list)

    @property
    def refused(self) -> Optional[Check]:
        return next((c for c in self.checks if not c.ok), None)


def is_safety(name: str, phones: List[Phone]) -> bool:
    """A phone whose failure is more than an inconvenience: an analog adapter (Grandstream's HT series: an elevator's line, an alarm, a fax) or a user
    named for what it is (the Elevator)."""
    return bool(SAFETY_NAME.search(name)) or any((p.model or "").upper().startswith("HT") for p in phones)


def _rotation(db: Session, ps: PhoneSystem, extension: str) -> Optional[PasswordRotation]:
    return db.execute(select(PasswordRotation).where(PasswordRotation.phone_system_id == ps.id, PasswordRotation.extension == extension,
                                                     PasswordRotation.state.in_(("applying", "done")))).scalar_one_or_none()


def registrations(agent: Any, domain: str, extension: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """The extension's Grandstream registrations, and the call legs on it, as vox-agent's `live` gives them (read only)."""
    live = agent.live(domain)
    regs = [r for r in live.get("registrations") or [] if r.get("extension") == extension and "grandstream" in str(r.get("agent", "")).lower()]
    legs = [c for c in live.get("channels") or [] if extension in (c.get("cid_num"), c.get("dest"), c.get("callee_num"), c.get("presence"))]
    return regs, legs


def _left(regs: List[Dict[str, Any]]) -> int:
    return max((r.get("expires_s") or 0 for r in regs), default=0)


def _conn_id(db: Session) -> Any:
    """The GDMS connection's id (a run has a client, so the connection exists)."""
    return db.execute(select(GdmsConnection.id)).scalar_one()


def _server_id(db: Session, ps: PhoneSystem, client: GdmsClient) -> int:
    row = db.get(GdmsSipServer, (ps.id, _conn_id(db)))
    if row is not None:
        return row.gdms_server_id
    found = next((s for s in client.sip_server_list() if s.get("sipServer") == ps.domain_name), None)
    return int(found["id"]) if found else 0


def gather(db: Session, ps: PhoneSystem, extension: str, elevator: bool, client: GdmsClient, connect: service.Connect, resuming: bool = False) -> Facts:
    """Every check, in order, each a yes or a no with its words; nothing is written. `resuming`: a rotation is already under way for this extension (its
    extension may already have a stored password, and its phone may already be off the adopted list)."""
    f = Facts(extension)
    v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id, PhoneSystemVersion.number == ps.published_version)).scalar_one_or_none()
    doc = Document.model_validate(v.document) if v else None
    user = next((u for u in doc.users.values() if u.extension == extension), None) if doc else None
    f.user_name = user.name if user else ""
    f.phones = list(db.execute(select(Phone).where(Phone.phone_system_id == ps.id, Phone.extension == extension, Phone.state != "removed")).scalars())
    add = f.checks.append
    add(Check("the phone system was taken over in place and is published", ps.adoption is not None and doc is not None))
    add(Check(f"extension {extension} is a user of the published phone system", user is not None, f.user_name))
    add(Check("its extension is a hand-built one (PhotonVox holds no password for it yet)", enroll.original_extension(ps, extension)
              and (resuming or db.get(EngineSecret, (ps.id, f"extension:{extension}")) is None)))
    add(Check("it is not a safety phone (an analog adapter, or the Elevator): refused unless --elevator is given", elevator or not is_safety(f.user_name, f.phones)))
    add(Check("exactly one live phone is on it, adopted from GDMS", len(f.phones) == 1 and (resuming or f.phones[0].adopted), f"{len(f.phones)} phone(s)"))
    detail = ""
    try:
        f.account = enroll._find_account(client, ps, extension) or {}
        f.server_id = _server_id(db, ps, client)
    except GdmsError as err:
        detail = f"GDMS did not answer ({err.code})"
    add(Check("GDMS has the extension's account on the phone system's SIP server", bool(f.account) and bool(f.server_id), detail))
    online = False
    if f.phones and not detail:
        try:
            row = next((d for d in client.device_list(f.phones[0].mac) if enroll._bare(d.get("mac", "")) == f.phones[0].mac), None)
            online = bool(row and row.get("status") == 1)
        except GdmsError:
            online = False
    add(Check("the phone is online in GDMS (it can be told)", online))
    eng, agent = connect(db.get(PbxInstance, ps.instance_id))
    try:
        value, why = passwords.read(eng, str(ps.domain_uuid), extension), ""
    except passwords.PasswordError as err:
        value, why = None, f"the engine would not say ({err.kind}): is gate-ext-password.sh applied?"
    finally:
        eng.dispose()
    add(Check("the engine's password can be read (the one function is applied)", bool(value), why or (f"{len(value)} characters" if value else "")))
    try:
        regs, legs = registrations(agent, ps.domain_name, extension)
        agent_ok, why = bool(getattr(agent, "available", True)), ""
    except Exception as err:  # noqa: BLE001 - vox-agent unreachable (or none): the run stops, with the kind
        regs, legs, agent_ok, why = [], [], False, f"vox-agent did not answer ({type(err).__name__})"
    add(Check("vox-agent answers and can clear the engine's cache", agent_ok, why))
    add(Check("nobody is on a call on this extension", agent_ok and not legs, f"{len(legs)} call leg(s)" if legs else ""))
    add(Check("the phone is registered on the engine now (so its return can be seen)", bool(regs), f"{len(regs)} registration(s)"))
    busy = service.busy(db, ps)
    add(Check("no publish is queued or running", busy is None, f"version {busy.number} is {busy.state}" if busy else ""))
    other = db.execute(select(PasswordRotation).where(PasswordRotation.phone_system_id == ps.id, PasswordRotation.extension != extension,
                                                      PasswordRotation.state == "applying")).first()
    add(Check("no other extension's rotation is under way (one at a time)", other is None))
    return f


def _would(f: Facts, wait_s: int, reboot: bool) -> List[str]:
    phone = f.phones[0]
    return [
        "make a new 24-character password; seal it and the old one beside the record before anything is written",
        f"the ENGINE first: set extension {f.extension}'s password (this row only, and only if it still holds the old one) and clear its directory cache entry; "
        "the registered phone keeps working: its registration stays valid until it expires",
        f"then GDMS: edit SIP account {f.account['id']} to the new password, which GDMS pushes to the phone ({phone.model or 'phone'} {phone.mac})",
        f"wait up to {wait_s} s for the phone to come back: online and synchronized in GDMS, line 1 Up, and a fresh registration on the engine"
        + ("; once, halfway, ask GDMS to reboot it" if reboot else ""),
        "if it does not: put the old password back at once, GDMS first, then the engine, and say so (exit 1)",
        "if it does: seal the new password as the extension's own, record GDMS's account as PhotonVox's, and clear the phone's 'adopted' mark",
    ]


def dry_run(db: Session, ps: PhoneSystem, extension: str, *, elevator: bool, wait_s: int, reboot: bool, client: GdmsClient, connect: service.Connect) -> Dict[str, Any]:
    """What an `--apply` would do and whether it would be refused, with nothing written."""
    row = _rotation(db, ps, extension)
    f = gather(db, ps, extension, elevator, client, connect, resuming=row is not None)
    refused = f.refused
    out: Dict[str, Any] = {"extension": extension, "dry_run": True, "user": f.user_name or None,
                           "phones": [{"mac": p.mac, "model": p.model, "adopted": bool(p.adopted)} for p in f.phones],
                           "checks": [c.view() for c in f.checks], "refused": refused.view() if refused else None,
                           "would": [] if refused else _would(f, wait_s, reboot)}
    if row is not None:
        out["rotation"] = {"state": row.state, "steps": list(row.steps or [])}
    return out


# ---- the steps ----

def _mark(db: Session, row: PasswordRotation, step: str) -> None:
    if step not in (row.steps or []):
        row.steps = [*(row.steps or []), step]
    db.commit()      # recorded at once: a later failure must not forget what the engine and GDMS now hold


def _engine_to(db: Session, ps: PhoneSystem, extension: str, want: str, other: str, connect: service.Connect) -> None:
    """The engine's password for the extension becomes `want` (it is `other` now, or already `want`), its cache entry cleared."""
    eng, agent = connect(db.get(PbxInstance, ps.instance_id))
    try:
        now = passwords.read(eng, str(ps.domain_uuid), extension)
        if now == want:                 # an earlier try got this far (its cache clear is asked again: harmless)
            entry = passwords.cache_entry(eng, str(ps.domain_uuid), extension)
        elif now != other:
            raise ConvertError("engine_changed", "The engine holds a password that is neither of the two this rotation knows: someone changed it. Nothing was written.")
        else:
            entry = passwords.change(eng, str(ps.domain_uuid), extension, want, other)
    except passwords.PasswordError as err:
        raise ConvertError("engine_refused", f"The engine would not change the password ({err.kind}).") from None
    finally:
        eng.dispose()
    agent.clear_cache([entry])


def _edit(client: GdmsClient, f: Facts, password: str) -> None:
    """GDMS's account for the extension set to `password`, its names kept as they are."""
    a = f.account
    client.sip_account_edit(int(a["id"]), f.server_id, f.extension, password, str(a.get("displayName") or ""), account_name=str(a.get("accountName") or ""))


def _look(db: Session, ps: PhoneSystem, f: Facts, client: GdmsClient, connect: service.Connect) -> Dict[str, Any]:
    """One look at what the verification needs: GDMS's view of the phone, and the engine's registrations of the extension."""
    mac = f.phones[0].mac
    row = next((d for d in client.device_list(mac) if enroll._bare(d.get("mac", "")) == mac), None) or {}
    line = next((x for x in client.account_status(mac).get("sipAccountInfoList") or [] if x.get("account") == 1), None)
    eng, agent = connect(db.get(PbxInstance, ps.instance_id))
    eng.dispose()
    regs, _legs = registrations(agent, ps.domain_name, f.extension)
    return {"online": row.get("status") == 1, "synchronized": row.get("isSynchronized") == 1, "line_up": bool(line and line.get("accountStatus") == "Up"),
            "registrations": len(regs), "left": _left(regs)}


def _verify(db: Session, ps: PhoneSystem, f: Facts, client: GdmsClient, connect: service.Connect, before: int, wait_s: int, reboot: bool,
            sleep: Sleep, clock: Clock) -> Dict[str, Any]:
    """The phone is back when GDMS says it is online and synchronized with its line Up AND a fresh registration was seen: the time left on the extension's
    registration rose by more than the clock explains since the last look (a re-registration; an old one only counts down)."""
    start = clock()
    last, last_at, fresh, asked = before, start, False, False
    while True:
        try:
            seen = _look(db, ps, f, client, connect)
        except GdmsError as err:
            seen = {"online": False, "synchronized": False, "line_up": False, "registrations": 0, "left": 0, "gdms_error": err.code}
        now = clock()
        if seen["registrations"]:
            fresh = fresh or seen["left"] > last - (now - last_at) + RISE_S
            last, last_at = seen["left"], now
        seen["fresh_registration"], seen["reboot_asked"] = fresh, asked
        back = bool(seen["online"] and seen["synchronized"] and seen["line_up"] and seen["registrations"] and fresh)
        if back or now - start >= wait_s:
            return {"back": back, "seconds": round(now - start), **seen}
        if reboot and not asked and now - start >= wait_s / 2:
            client.reboot(f.phones[0].mac)
            asked = True
        sleep(POLL_S)


def _put_back(db: Session, ps: PhoneSystem, row: PasswordRotation, f: Facts, client: GdmsClient, connect: service.Connect) -> Optional[str]:
    """The old password back: GDMS first (a phone that never took the new one is told what it already holds; one that did is told the old one), then
    the engine, back to back, so the engine is the old one's again before a phone can offer it. Returns a note when GDMS could not be told (then the
    engine is put back only if GDMS was never confirmed to hold the new one); a rotation with a note stays `applying`, for `--undo` to finish."""
    old, new = crypto.unseal(row.old_sealed), crypto.unseal(row.new_sealed)
    note: Optional[str] = None
    try:
        _edit(client, f, old)
        _mark(db, row, "gdms_restored")
    except GdmsError as err:
        if "gdms_changed" in (row.steps or []):
            return f"GDMS did not answer ({err.code}) while the old password was being put back; GDMS and the engine still agree on the new one. Run --undo again when GDMS answers."
        note = f"GDMS did not answer ({err.code}) while the old password was being put back; it was never confirmed to hold the new one. Run --undo again when GDMS answers, to be sure."
    _engine_to(db, ps, f.extension, old, new, connect)
    _mark(db, row, "engine_restored")
    return note


def _record_done(db: Session, ps: PhoneSystem, row: PasswordRotation, f: Facts, operator: str) -> None:
    """The new password is the extension's own now: sealed as its engine_secret, GDMS's account recorded as PhotonVox's, the phone no longer adopted."""
    conn = _conn_id(db)
    db.merge(EngineSecret(phone_system_id=ps.id, label=f"extension:{f.extension}", tenant_id=ps.tenant_id, sealed=row.new_sealed))
    acct = db.get(GdmsSipAccount, (ps.id, f.extension, conn))
    if acct is None:
        acct = GdmsSipAccount(phone_system_id=ps.id, extension=f.extension, connection_id=conn, tenant_id=ps.tenant_id, gdms_account_id=int(f.account["id"]))
        db.add(acct)
    acct.origin, acct.secret_hash = "created", enroll.secret_hash(crypto.unseal(row.new_sealed))
    acct.display_name = str(f.account.get("displayName") or "")[:100]
    cleared = [p for p in f.phones if p.adopted]
    for p in cleared:
        p.adopted = False
    row.phones = [p.mac for p in cleared]
    row.state, row.error = "done", ""
    audit.record(db, actor_id=None, actor_label=operator, actor_source="platform", action="phones.password_taken_over", tenant_id=ps.tenant_id,
                 target_type="phone_system", target_id=ps.id, extension=f.extension, phones=row.phones)
    db.commit()


def _restored(db: Session, ps: PhoneSystem, row: PasswordRotation, extension: str, operator: str, why: str) -> None:
    row.state = "restored"
    audit.record(db, actor_id=None, actor_label=operator, actor_source="platform", action="phones.password_restored", tenant_id=ps.tenant_id,
                 target_type="phone_system", target_id=ps.id, extension=extension, why=why)
    db.commit()


def apply(db: Session, ps: PhoneSystem, extension: str, *, elevator: bool = False, wait_s: int = WAIT_S, reboot: bool = False, operator: str = OPERATOR,
          client: GdmsClient, connect: service.Connect, sleep: Sleep = time.sleep, clock: Clock = time.monotonic) -> Dict[str, Any]:
    """The rotation: checks, the engine, GDMS, verification within the bound, and the automatic restore. `state` of the answer: `done`; `refused` (a
    check failed: nothing was changed); `restored` (not back in time, or a step failed after the engine changed: the old password is back); or
    `applying` (stopped part way: `--apply` continues, `--undo` puts the old password back)."""
    row = _rotation(db, ps, extension)
    if row is not None and row.state == "done":
        return {"extension": extension, "state": "done", "steps": list(row.steps or []), "note": "already done: --undo puts the old password back, --finalize forgets it"}
    f = gather(db, ps, extension, elevator, client, connect, resuming=row is not None)
    refused = f.refused
    if refused is not None:
        return {"extension": extension, "state": "refused", "refused": refused.view(), "checks": [c.view() for c in f.checks], "changed_nothing": row is None}
    if row is None:
        eng, _agent = connect(db.get(PbxInstance, ps.instance_id))
        try:
            old = passwords.read(eng, str(ps.domain_uuid), extension) or ""
        finally:
            eng.dispose()
        row = PasswordRotation(tenant_id=ps.tenant_id, phone_system_id=ps.id, extension=extension, state="applying", operator=operator[:80],
                               old_sealed=crypto.seal(old), new_sealed=crypto.seal(new_secret("sip")), gdms_account_id=int(f.account["id"]))
        db.add(row)
        db.commit()                     # both passwords are sealed beside the record before the first write
    out: Dict[str, Any] = {"extension": extension, "phone": f.phones[0].mac, "wait_s": wait_s}
    old, new = crypto.unseal(row.old_sealed), crypto.unseal(row.new_sealed)
    _eng, agent = connect(db.get(PbxInstance, ps.instance_id))
    _eng.dispose()
    before = _left(registrations(agent, ps.domain_name, extension)[0])        # the registration's time left, just before the engine changes
    verdict: Dict[str, Any] = {"back": False}
    why = "not back in time"
    try:
        _engine_to(db, ps, extension, new, old, connect)
        _mark(db, row, "engine_changed")
        _edit(client, f, new)
        _mark(db, row, "gdms_changed")
        verdict = _verify(db, ps, f, client, connect, before, wait_s, reboot, sleep, clock)
    except ConvertError as err:             # the engine refused before it wrote: no password is different anywhere
        row.state, row.error = ("restored" if not row.steps else "applying"), err.message
        db.commit()
        return {**out, "state": row.state, "error": err.message, "steps": list(row.steps or []), "changed_nothing": True}
    except Exception as err:  # noqa: BLE001 - anything else after the first write (GDMS, the agent): the old password back, whatever the cause
        why = f"{type(err).__name__} while the new password was being set"
        if isinstance(err, GdmsError):
            why = f"GDMS refused or did not answer ({err.code})"
    out["verification"] = verdict
    if verdict["back"]:
        _mark(db, row, "verified")
        _record_done(db, ps, row, f, operator)
        return {**out, "state": "done", "steps": list(row.steps or []), "note": "the phone is back on the new password; --undo puts the old one back, --finalize forgets it"}
    note = _put_back(db, ps, row, f, client, connect)
    if note is not None:
        row.error = note
        db.commit()
        return {**out, "state": "applying", "error": note, "steps": list(row.steps or [])}
    _restored(db, ps, row, extension, operator, why)
    left = _left(registrations(agent, ps.domain_name, extension)[0])
    return {**out, "state": "restored", "steps": list(row.steps or []), "phone_registered": left > 0, "note": f"{why}: the old password was put back"}


def undo(db: Session, ps: PhoneSystem, extension: str, *, wait_s: int = WAIT_S, operator: str = OPERATOR, client: GdmsClient, connect: service.Connect,
         sleep: Sleep = time.sleep, clock: Clock = time.monotonic) -> Dict[str, Any]:
    """The old password back everywhere (a done rotation, or one stopped part way), the phone adopted again, the new password forgotten."""
    row = _rotation(db, ps, extension)
    if row is None:
        return {"extension": extension, "state": "nothing", "note": "no rotation of this extension is under way or done"}
    if not row.old_sealed:
        return {"extension": extension, "state": row.state, "note": "the old password was forgotten (--finalize); there is nothing to put back"}
    f = gather(db, ps, extension, True, client, connect, resuming=True)
    needed = next((c for c in f.checks if not c.ok and c.what.startswith(("GDMS has", "the engine's password", "vox-agent", "the phone is online"))), None)
    if needed is not None:
        return {"extension": extension, "state": row.state, "refused": needed.view(), "changed_nothing": True}
    was_done = row.state == "done"
    _eng, agent = connect(db.get(PbxInstance, ps.instance_id))
    _eng.dispose()
    before = _left(registrations(agent, ps.domain_name, extension)[0])
    note = _put_back(db, ps, row, f, client, connect)
    if note is not None:
        row.error = note
        db.commit()
        return {"extension": extension, "state": "applying", "error": note, "steps": list(row.steps or [])}
    verdict = _verify(db, ps, f, client, connect, before, wait_s, False, sleep, clock) if was_done else {"back": True}
    if was_done:                                    # PhotonVox's own record of the password goes; GDMS's account is as it was found; the phones are adopted again
        db.execute(delete(EngineSecret).where(EngineSecret.phone_system_id == ps.id, EngineSecret.label == f"extension:{extension}"))
        db.execute(update(GdmsSipAccount).where(GdmsSipAccount.phone_system_id == ps.id, GdmsSipAccount.extension == extension).values(origin="existing", secret_hash=""))
        db.execute(update(Phone).where(Phone.phone_system_id == ps.id, Phone.mac.in_(row.phones or [])).values(adopted=True))
    _restored(db, ps, row, extension, operator, "undo")
    return {"extension": extension, "state": "restored", "steps": list(row.steps or []), "verification": verdict,
            "note": "the old password is back in the engine and in GDMS" + ("" if verdict["back"] else "; the phone has not been seen registering again yet: look at it")}


def finalize(db: Session, ps: PhoneSystem, extension: str, operator: str = OPERATOR) -> Dict[str, Any]:
    """Forget the old password (a done rotation only): after it `--undo` has nothing to put back."""
    row = _rotation(db, ps, extension)
    if row is None or row.state != "done":
        return {"extension": extension, "state": row.state if row else "nothing", "note": "only a done rotation can be finalized"}
    row.old_sealed, row.state = "", "forgotten"
    audit.record(db, actor_id=None, actor_label=operator, actor_source="platform", action="phones.password_old_forgotten", tenant_id=ps.tenant_id,
                 target_type="phone_system", target_id=ps.id, extension=extension)
    db.commit()
    return {"extension": extension, "state": "forgotten", "note": "the old password is forgotten; the new one is the extension's own"}
