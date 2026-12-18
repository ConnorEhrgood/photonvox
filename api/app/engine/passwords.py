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
- **Set:** `set_password`, one extension's `password` column set to a value the caller gives, with no compare and no read (a removal's new password: phones/retire.py).
  It needs neither the read function nor any old value: the goal is that the password the removed phone holds stops working, so whatever the row held is replaced.
  The row is locked (`for update`) and must be there exactly once, so a missing extension is `missing` and nothing is written; the write role already has UPDATE on the
  table. A failure says whether it came at the commit (`PasswordError.sent`: the value may have reached the engine) or before it (nothing was written). A conversion never uses it: `change` is its write, because a conversion must not write over a change somebody else made.
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine


NO_FUNCTION = ("not_installed", "not_allowed")      # the kinds `read` and `change` give when engine/live/gate-ext-password.sql is not applied (or this login may not run it)


class PasswordError(Exception):
    """The engine would not read or change a password. `kind` is a plain reason, never a value from the engine. `sent`: the failure came at the commit of a write
    (`set_password`), so the new value may have reached the engine; false for every failure before that (not connected, a statement refused: the transaction is
    rolled back and nothing was written)."""

    def __init__(self, kind: str, sent: bool = False) -> None:
        super().__init__(kind)
        self.kind = kind
        self.sent = sent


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


def set_password(engine: Engine, domain_uuid: str, extension: str, new: str) -> str:
    """Set the extension's password to `new`, whatever it holds now; returns the directory cache entry to clear. The extension's row is locked first (`for update`) and
    must be there exactly once: PasswordError("missing") when the extension is not in the domain given (or is there twice), nothing written; otherwise the failure's kind
    (`sent` true only when the commit itself failed: the value may then have reached the engine). Both statements are scoped by the domain, so another domain's extension
    of the same number is never touched. This function has no check of its own that the domain is one PhotonVox manages: on the engine the restrictive row policies
    (gate-rw-scope) make a domain that is not on the list read as missing. Writing the same value again is harmless (a retry of the same change)."""
    sent = False
    try:
        with engine.begin() as conn:
            rows = conn.execute(text("select 1 from v_extensions where domain_uuid = cast(:d as uuid) and extension = :e for update"),
                                {"d": domain_uuid, "e": extension}).all()
            if len(rows) != 1:
                raise PasswordError("missing")
            conn.execute(text("update v_extensions set password = :p, update_date = now() where domain_uuid = cast(:d as uuid) and extension = :e"),
                         {"p": new, "d": domain_uuid, "e": extension})
            context = user_context(conn, domain_uuid, extension)
            sent = True                                         # only the commit is left
    except PasswordError:
        raise
    except Exception as e:  # noqa: BLE001
        raise PasswordError(_kind(e), sent) from None
    return f"directory.{extension}@{context}"


def _kind(e: BaseException) -> str:
    """What failed, in words that hold no value: the exception's class, and for the database's refusals which kind."""
    name = type(e).__name__
    orig = getattr(e, "orig", None)
    code = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    return {"42883": "not_installed", "42501": "not_allowed"}.get(str(code), name)
