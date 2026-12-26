"""Photon's GDMS credentials at rest (ARCHITECTURE §12: encrypted, never logged; used for nothing else). CRITICAL module (100% branch coverage).

They arrive in a key file Connor writes (`~/keys/gdms.env` on the runner, mode 600: GDMS_HOST, GDMS_CLIENT_ID, GDMS_CLIENT_SECRET, GDMS_USERNAME,
GDMS_PASSWORD, GDMS_ORG_ID, optionally GDMS_ROOT_SITE_ID) and are stored by `python -m app.manage gdms set <file>`:
- the client secret sealed with SECRETS_KEY (app/crypto.py);
- the password never: only sha256(md5(password)), what the token call sends, and that sealed too;
- the push receiver's token is made here, shown once to the operator (it goes into GDMS's callback address) and kept as its SHA-256.
`describe` is all that is ever printed about a key file: which names are present and how long each value is.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import stat
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import crypto
from app.gdms import signing
from app.gdms.client import Credentials
from app.models import GdmsConnection

NAMES = ("GDMS_HOST", "GDMS_CLIENT_ID", "GDMS_CLIENT_SECRET", "GDMS_USERNAME", "GDMS_PASSWORD", "GDMS_ORG_ID", "GDMS_ROOT_SITE_ID",
         "GDMS_API_VERSION")
REQUIRED = ("GDMS_HOST", "GDMS_CLIENT_ID", "GDMS_CLIENT_SECRET", "GDMS_USERNAME", "GDMS_PASSWORD")
HOSTS = ("www.gdms.cloud", "eu.gdms.cloud", "api.gdms.cloud")       # the reference's (docs/GDMS.md §1)


class CredentialError(ValueError):
    """A key file or a stored connection that cannot be used. The message never holds a value."""


def parse_env(text: str, names: Sequence[str] = NAMES) -> Dict[str, str]:
    """KEY=VALUE lines (blank lines and # comments skipped; optional `export `; one pair of surrounding quotes removed). Unknown names are
    ignored, so a file may hold other things."""
    out: Dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if key in names:
            out[key] = value
    return out


def describe(env: Dict[str, str]) -> List[str]:
    """What may be printed about a key file: each known name, present or not, and its value's length. Never a value."""
    return [f"{n}: {'present, ' + str(len(env[n])) + ' characters' if n in env else 'absent'}" for n in NAMES]


def file_mode_ok(mode: int) -> bool:
    """The key file is readable by its owner only (no group or other bits)."""
    return not (stat.S_IMODE(mode) & 0o077)


def _int(env: Dict[str, str], name: str) -> Optional[int]:
    v = env.get(name, "").strip()
    if not v:
        return None
    if not v.isdigit():
        raise CredentialError(f"{name} must be a number")
    return int(v)


def checked(env: Dict[str, str]) -> Dict[str, object]:
    """The connection's fields from a key file, refused when one is missing or odd. The password becomes its hash here and goes no further."""
    missing = [n for n in REQUIRED if not env.get(n)]
    if missing:
        raise CredentialError("missing: " + ", ".join(missing))
    host = env["GDMS_HOST"].strip().lower()
    if host not in HOSTS:
        raise CredentialError("GDMS_HOST must be one of " + ", ".join(HOSTS))
    version = env.get("GDMS_API_VERSION", "v1.0.0")
    if version not in ("v1.0.0", "v1.1.0"):
        raise CredentialError("GDMS_API_VERSION must be v1.0.0 or v1.1.0")
    return {"host": host, "api_version": version, "client_id": env["GDMS_CLIENT_ID"], "client_secret": env["GDMS_CLIENT_SECRET"],
            "username": env["GDMS_USERNAME"], "password_hash": signing.password_hash(env["GDMS_PASSWORD"]),
            "org_id": _int(env, "GDMS_ORG_ID"), "root_site_id": _int(env, "GDMS_ROOT_SITE_ID")}


def credentials_from_env(env: Dict[str, str]) -> Credentials:
    """For a read-only check straight from the key file, without storing anything."""
    c = checked(env)
    return Credentials(host=str(c["host"]), client_id=str(c["client_id"]), client_secret=str(c["client_secret"]), username=str(c["username"]),
                       password_hash=str(c["password_hash"]), org_id=c["org_id"], api_version=str(c["api_version"]))   # type: ignore[arg-type]


def store(db: Session, env: Dict[str, str], name: str = "default") -> Tuple[GdmsConnection, str]:
    """Create or replace the named connection from a key file. Returns it and a new push token (to put in GDMS's callback address once; it
    replaces any earlier one). The caller commits."""
    c = checked(env)
    row = db.execute(select(GdmsConnection).where(GdmsConnection.name == name)).scalar_one_or_none()
    if row is None:
        row = GdmsConnection(name=name)
        db.add(row)
    token = secrets.token_urlsafe(32)
    row.host, row.api_version, row.client_id, row.username = c["host"], c["api_version"], c["client_id"], c["username"]
    row.client_secret_sealed, row.password_hash_sealed = crypto.seal(str(c["client_secret"])), crypto.seal(str(c["password_hash"]))
    row.org_id, row.root_site_id, row.notify_token_hash = c["org_id"], c["root_site_id"], token_hash(token)
    row.last_error = ""
    return row, token


def load(db: Session, name: str = "default") -> Optional[Tuple[GdmsConnection, Credentials]]:
    """The named connection and its credentials (unsealed, in memory only), or None when Photon has not connected GDMS."""
    row = db.execute(select(GdmsConnection).where(GdmsConnection.name == name)).scalar_one_or_none()
    if row is None:
        return None
    try:
        creds = Credentials(host=row.host, client_id=row.client_id, client_secret=crypto.unseal(row.client_secret_sealed),
                            username=row.username, password_hash=crypto.unseal(row.password_hash_sealed), org_id=row.org_id,
                            api_version=row.api_version)
    except Exception:  # noqa: BLE001 - a key rotated away, a damaged value: say so without the value
        raise CredentialError("the stored GDMS credentials cannot be unsealed with SECRETS_KEY") from None
    return row, creds


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def notify_token_ok(row: Optional[GdmsConnection], presented: str) -> bool:
    """Whether a push notice carries the connection's token (constant-time; no connection or no token set: never)."""
    if row is None or not row.notify_token_hash or not presented:
        return False
    return hmac.compare_digest(row.notify_token_hash, token_hash(presented))
