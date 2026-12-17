"""One extension's SIP password on the engine, read and changed by the adapter (docs/ENGINE.md, "Hickory fully managed"). CRITICAL module (100%
branch coverage): it touches passwords.

- **Read:** only through `photonvox_extension_password(domain, extension)`, the one function engine/live/gate-ext-password.sql gives the write
  role: one extension at a time, and only in a domain PhotonVox manages (HUEPC "adopted", a domain it added "created"). The role has no grant on
  the column itself (gate-1c.sql withholds it), so a missing function, a role without the grant and an unmanaged domain all read as "not readable",
  and nothing is guessed. A password is never put in an exception, a log line or a return value but the one the caller asked for: a failed
  statement's error carries its parameters, so every error is cut down to its kind here.
- **Change:** `change`, one extension's `password` column by the domain and extension (the write role already has UPDATE on the table: no new
  grant), only to a value the caller gives, never one it did not read first (`expect`): a password that is not the one the caller saw is a
  change somebody else made, and nothing is written. The row is locked (`for update`) before the compare, so the compare and the write are one
  atomic step and a change made at the same moment is never written over. The engine's cache entry for the extension is the caller's to clear (the agent).
- **Change without the read:** `change_untouched`, for an extension whose password PhotonVox itself holds sealed (`engine_secret`) on an engine where the read
  function is not installed (`NO_FUNCTION`). The write role cannot compare a password it cannot read (an UPDATE's WHERE on the column needs SELECT on it), so the
  compare is made on what the role CAN read: the row's own bookkeeping. PhotonVox's inserts leave `update_user` and `update_date` empty and every edit through
  FusionPBX fills them, so a row with neither (or none older than the change under way) has not been edited by anyone since PhotonVox wrote its password. Weaker
  than `change` (a direct SQL edit that leaves the bookkeeping alone is not seen), which is why `change` is always used when the function is there.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine


NO_FUNCTION = ("not_installed", "not_allowed")      # the kinds `read` and `change` give when engine/live/gate-ext-password.sql is not applied (or this login may not run it)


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


def user_context(conn: Connection, domain_uuid: str, extension: str) -> Optional[str]:
    """The extension's directory context (a column the read-only login may read): its cache entry is `directory.<extension>@<context>`."""
    return conn.execute(text("select user_context from v_extensions where domain_uuid = cast(:d as uuid) and extension = :e"),
                        {"d": domain_uuid, "e": extension}).scalar()


def cache_entry(engine: Engine, domain_uuid: str, extension: str) -> str:
    """The extension's directory cache entry on the engine (what vox-agent deletes so the next registration reads the row again)."""
    try:
        with engine.connect() as conn:
            context = user_context(conn, domain_uuid, extension)
    except Exception as e:  # noqa: BLE001
        raise PasswordError(_kind(e)) from None
    return f"directory.{extension}@{context}"


def change(engine: Engine, domain_uuid: str, extension: str, new: str, expect: str) -> str:
    """Set the extension's password to `new` if it is now `expect`; returns the directory cache entry to clear. The extension's row is locked first
    (`for update`: a change made by someone else at the same moment finishes first and is then seen, or waits for this one), so the compare and
    the write are one atomic step. PasswordError("changed") when the engine holds another password than `expect` (nothing written), ("missing")
    when the extension is not in the domain (or is there twice, or its domain is not one PhotonVox manages), and the failure's kind."""
    try:
        with engine.begin() as conn:
            rows = conn.execute(text("select 1 from v_extensions where domain_uuid = cast(:d as uuid) and extension = :e for update"),
                                {"d": domain_uuid, "e": extension}).all()
            if len(rows) != 1:
                raise PasswordError("missing")
            now = conn.execute(text("select photonvox_extension_password(cast(:d as uuid), :e)"), {"d": domain_uuid, "e": extension}).scalar()
            if now is None:
                raise PasswordError("missing")
            if now != expect:
                raise PasswordError("changed")
            conn.execute(text("update v_extensions set password = :p, update_date = now() where domain_uuid = cast(:d as uuid) and extension = :e"),
                         {"p": new, "d": domain_uuid, "e": extension})
            context = user_context(conn, domain_uuid, extension)
    except PasswordError:
        raise
    except Exception as e:  # noqa: BLE001
        raise PasswordError(_kind(e)) from None
    return f"directory.{extension}@{context}"


def change_untouched(engine: Engine, domain_uuid: str, extension: str, new: str, since: datetime) -> str:
    """Set the extension's password to `new` without reading the old one, only if nobody has edited the row since `since` (the module's words); returns the
    directory cache entry to clear. The row is locked first. PasswordError("changed") when the row shows an edit by someone (`update_user` filled, or an
    `update_date` older than `since`: nothing written); a row PhotonVox's own earlier try of this very change updated (its `update_date` is not older than
    `since`) is written again with the same value, which is what a retry needs. ("missing") when the extension is not in the domain (or is there twice, or its
    domain is not one PhotonVox manages), and the failure's kind."""
    try:
        with engine.begin() as conn:
            rows = conn.execute(text("select update_user, update_date from v_extensions where domain_uuid = cast(:d as uuid) and extension = :e for update"),
                                {"d": domain_uuid, "e": extension}).all()
            if len(rows) != 1:
                raise PasswordError("missing")
            if rows[0].update_user is not None or (rows[0].update_date is not None and rows[0].update_date < since):
                raise PasswordError("changed")
            conn.execute(text("update v_extensions set password = :p, update_date = now() where domain_uuid = cast(:d as uuid) and extension = :e"),
                         {"p": new, "d": domain_uuid, "e": extension})
            context = user_context(conn, domain_uuid, extension)
    except PasswordError:
        raise
    except Exception as e:  # noqa: BLE001
        raise PasswordError(_kind(e)) from None
    return f"directory.{extension}@{context}"


def _kind(e: BaseException) -> str:
    """What failed, in words that hold no value: the exception's class, and for the database's refusals which kind."""
    name = type(e).__name__
    orig = getattr(e, "orig", None)
    code = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    return {"42883": "not_installed", "42501": "not_allowed"}.get(str(code), name)
