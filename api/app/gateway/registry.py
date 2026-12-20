"""One phone system's registry for its engine's vox-gateway (docs/A1-PLAN.md D3–D5, §6.4, §8.4; contract/gateway/v1): which lines the
PhotonVox app may use, with their SIP credentials, and which devices may connect, as one snapshot sealed for the gateway. Pure: no database,
no network. CRITICAL module (100% branch coverage).

- **build** makes the snapshot from the published document, the phone system's devices and links, and its SIP passwords (asked for through
  `secret_for`, only for the lines a device uses: D5). A device is carried as active while it is not revoked, its user is in the published
  document, and, when it was enrolled with PhotonID, its person is still linked to that line (a paired device has no person). Lines are
  exactly the users with an active device. A device revoked in the last 30 days is a `signed_out` tombstone, so its holder is told to wipe.
  The snapshot always passes `registry.schema.json` and the contract's rules across fields (tests/unit/test_gateway_registry.py).
- **content_hash** is an HMAC under the gateway secret of the snapshot without its revision and time, so the sweep can tell whether a
  gateway holds what vox-api would send now without keeping the credentials anywhere else.
- **stamp** adds the revision (`max(previous + 1, unix ms)`, D3) and the time; **seal** is HKDF-SHA256 → AES-256-GCM over the compact JSON,
  with the instance, domain and revision as associated data (contract/gateway/v1 README "Sealing"; the vectors reproduce it byte for byte).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app import devices

SCHEMA = "photonvox-registry.v1"
TOMBSTONE_DAYS = 30                  # a signed-out device is listed this long, so its holder can be told to wipe (§6.4)
MAX_DEVICES = 20000                  # registry.schema.json: 2000 lines of at most 10 active devices (app/devices.py MAX_DEVICES_PER_LINE)
MAX_REVISION = 2 ** 53 - 1           # JavaScript reads it exactly
NONCE_BYTES = 12
# The contract's forms: a credential outside it is not sent (the line is then unavailable), a domain outside it is not pushed (sync.py).
CREDENTIAL = re.compile(r"[!-~]{8,128}")
PUSH_TOKEN = re.compile(devices.PUSH_TOKEN_RE)           # registry.schema.json $defs/push token
DOMAIN = re.compile(r"(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+")


@dataclass(frozen=True)
class Head:
    """Whose snapshot this is. `status` is the organization's: active, or suspended (its devices keep calling, §7.4)."""
    instance_id: str
    phone_system_id: str
    tenant_id: str
    domain: str
    status: str


@dataclass(frozen=True)
class Device:
    """What the snapshot needs of an `app_device` row."""
    id: uuid.UUID
    user_key: str
    person_id: Optional[uuid.UUID]          # None: paired with an admin's code
    platform: str
    public_key: str
    wake: str
    revoked_at: Optional[datetime]
    push_token: Optional[str] = None        # the FCM registration token, unsealed by the caller, for a device whose wake is fcm (A3, D14)


def iso_ms(t: datetime) -> str:
    """RFC 3339 in UTC with milliseconds, as the contracts write every time."""
    t = t.astimezone(timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def unix_ms(t: datetime) -> int:
    return int(t.timestamp() * 1000)


def next_revision(previous: int, now: datetime) -> int:
    """D3: one more than the last, and never behind the clock, so a database restored from a backup still pushes newer revisions."""
    revision = max(previous + 1, unix_ms(now))
    if revision > MAX_REVISION:
        raise ValueError("the registry revision has run past 2^53 - 1")
    return revision


def _active(d: Device, users: Mapping[str, Any], links: Mapping[str, uuid.UUID]) -> bool:
    return d.revoked_at is None and d.user_key in users and (d.person_id is None or links.get(d.user_key) == d.person_id)


def build(head: Head, users: Mapping[str, Any], devices: Sequence[Device], links: Mapping[str, uuid.UUID],
          secret_for: Callable[[str], Optional[str]], key: str, now: datetime) -> Tuple[Dict[str, Any], str]:
    """The snapshot without its revision and time, and its content hash. `users` are the published document's (each with name, extension and
    ring), `links` the phone system's user key -> person, `secret_for("extension:<ext>")` the extension's SIP password or None, `key` the
    gateway secret (for the hash only)."""
    active = sorted((d for d in devices if _active(d, users, links)), key=lambda d: str(d.id))
    cutoff = now - timedelta(days=TOMBSTONE_DAYS)
    gone = sorted((d for d in devices if d.revoked_at is not None and d.revoked_at > cutoff), key=lambda d: d.revoked_at, reverse=True)
    # Within the schema's cap the newest tombstones are kept (README "Size"): a device whose tombstone is left out gets 4401, not 4410.
    gone = sorted(gone[:max(0, MAX_DEVICES - len(active))], key=lambda d: str(d.id))
    lines: List[Dict[str, Any]] = []
    for user_key in sorted({d.user_key for d in active}):
        u = users[user_key]
        credential = secret_for(f"extension:{u.extension}")
        lines.append({"user": user_key, "extension": u.extension, "name": u.name, "ring": u.ring,
                      "credential": credential if credential is not None and CREDENTIAL.fullmatch(credential) else None})
    listed: List[Dict[str, Any]] = [_active_entry(d) for d in active]
    listed += [{"id": str(d.id), "user": d.user_key, "platform": d.platform, "public_key": d.public_key, "state": "signed_out",
                "until": iso_ms(d.revoked_at + timedelta(days=TOMBSTONE_DAYS))} for d in gone]
    body = {"schema": SCHEMA, "instance_id": head.instance_id, "phone_system_id": head.phone_system_id, "tenant_id": head.tenant_id,
            "domain": head.domain, "status": head.status, "lines": lines, "devices": listed}
    return body, content_hash(key, body)


def _active_entry(d: Device) -> Dict[str, Any]:
    """An active device as the snapshot lists it. A device woken by push carries its token (inside the sealed snapshot only); one whose wake is
    fcm but whose token is missing or outside the contract's form (a sealed token that no longer opens, say) is listed as waking nothing, so it
    rings only while it is connected and the snapshot is never refused for it."""
    entry: Dict[str, Any] = {"id": str(d.id), "user": d.user_key, "platform": d.platform, "public_key": d.public_key, "wake": d.wake}
    if d.wake == "fcm":
        if d.push_token is not None and PUSH_TOKEN.fullmatch(d.push_token):
            entry["push"] = {"kind": "fcm", "token": d.push_token}
        else:
            entry["wake"] = "none"
    entry["state"] = "active"
    return entry


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def content_hash(key: str, body: Mapping[str, Any]) -> str:
    """HMAC-SHA256 under the gateway secret of the snapshot without its revision and time: equal exactly when the gateway would hold the same."""
    rest = {k: v for k, v in body.items() if k not in ("revision", "issued_at")}
    return hmac.new(key.encode(), canonical(rest), hashlib.sha256).hexdigest()


def stamp(body: Mapping[str, Any], revision: int, issued_at: datetime) -> Dict[str, Any]:
    """The snapshot as sealed, in the contract's field order."""
    out: Dict[str, Any] = {}
    for k in ("schema", "instance_id", "phone_system_id", "tenant_id", "domain"):
        out[k] = body[k]
    out["revision"], out["issued_at"] = revision, iso_ms(issued_at)
    for k in ("status", "lines", "devices"):
        out[k] = body[k]
    return out


def plaintext(snapshot: Mapping[str, Any]) -> bytes:
    """Compact JSON in UTF-8 (README "Size": every snapshot the schema accepts then fits the 16 MiB PUT)."""
    return json.dumps(snapshot, separators=(",", ":"), ensure_ascii=False).encode()


def registry_key(secret: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"photonvox-gateway", info=b"registry.v1").derive(secret.encode())


def aad(instance_id: str, domain: str, revision: int) -> bytes:
    return f"photonvox-registry.v1\n{instance_id}\n{domain}\n{revision}".encode()


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def seal(secret: str, instance_id: str, domain: str, revision: int, text: bytes, nonce: Optional[bytes] = None) -> Dict[str, Any]:
    """The PUT body: the snapshot sealed under the gateway secret, bound to the instance, domain and revision. A random nonce; tests fix it."""
    nonce = os.urandom(NONCE_BYTES) if nonce is None else nonce
    sealed = nonce + AESGCM(registry_key(secret)).encrypt(nonce, text, aad(instance_id, domain, revision))
    return {"instance_id": instance_id, "revision": revision, "sealed": b64u(sealed)}
