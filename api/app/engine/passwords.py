"""One extension's SIP password on the engine, read by the adapter (docs/ENGINE.md, "Hickory fully managed"). CRITICAL module (100%
branch coverage): it touches passwords.

- **Read:** only through `photonvox_extension_password(domain, extension)`, the one function engine/live/gate-ext-password.sql gives the write
  role: one extension at a time, and only in a domain PhotonVox manages (HUEPC "adopted", a domain it added "created"). The role has no grant on
  the column itself (gate-1c.sql withholds it), so a missing function, a role without the grant and an unmanaged domain all read as "not readable",
  and nothing is guessed. A password is never put in an exception, a log line or a return value but the one the caller asked for: a failed
  statement's error carries its parameters, so every error is cut down to its kind here.
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine


class PasswordError(Exception):
    """The engine would not read or change a password. `kind` is a plain reason, never a value from the engine."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


def read(engine: Engine, domain_uuid: str, extension: str) -> Optional[str]:
    """The extension's SIP password, or None when the engine has no such extension in a managed domain. PasswordError when the function is not
    there or this login may not run it (the gate script has not been applied)."""
    try:
        with engine.connect() as conn:
            value = conn.execute(text("select photonvox_extension_password(cast(:d as uuid), :e)"), {"d": domain_uuid, "e": extension}).scalar()
    except Exception as e:  # noqa: BLE001 - cut to its kind: the statement's parameters travel with the error
        raise PasswordError(_kind(e)) from None
    return str(value) if value else None


def _kind(e: BaseException) -> str:
    """What failed, in words that hold no value: the exception's class, and for the database's refusals which kind."""
    name = type(e).__name__
    orig = getattr(e, "orig", None)
    code = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    return {"42883": "not_installed", "42501": "not_allowed"}.get(str(code), name)
