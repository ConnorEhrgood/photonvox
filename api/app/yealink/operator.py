"""The operator's side of Yealink phones (`python -m app.manage yealink ...`; docs/YEALINK.md, section 8). Nothing secret is ever printed."""
from __future__ import annotations

import re
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from app import audit
from app.gdms.credentials import parse_env
from app.models import YealinkConnection
from app.yealink import catalog, rps

OPERATOR = "operator (app.manage)"
USAGE = "yealink set < key-file | check | off | firmware [<version> <https url of the .rom> | <family> off]"
URL = re.compile(r"^https://[A-Za-z0-9.-]+(?::\d+)?/[A-Za-z0-9._~/()%,+-]+$")


def _record(s: Session, action: str, **detail: Any) -> None:
    audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action=action, target_type="yealink_connection", target_id="default", **detail)


def run(s: Session, args: List[str], stdin: Any) -> Dict[str, Any]:
    if args == ["set"]:
        env = parse_env(stdin.read(), rps.NAMES)
        try:
            row = rps.store(s, env)
        except rps.KeyFileError as e:
            raise SystemExit(f"not stored: {e}") from None
        s.flush()
        try:
            held = rps.client(s).check()            # type: ignore[union-attr]  # (the account was just stored)
        except rps.RpsError as e:
            raise SystemExit(f"not stored: {e.sentence()}") from None
        _record(s, "yealink.connected", host=row.host)
        s.commit()
        return {"stored": True, "host": row.host, "phones_in_the_account": held, "key_file": [f"{n}: {len(env[n])} characters" for n in rps.NAMES]}
    row = s.get(YealinkConnection, "default")
    if args and args[0] == "firmware":
        return _firmware(s, args[1:])
    if args not in (["check"], ["off"]):
        raise SystemExit(USAGE)
    if row is None or not row.host:
        raise SystemExit("Photon's Yealink account is not connected (yealink set)")
    if args == ["check"]:
        return {"host": row.host, "phones_in_the_account": rps.client(s).check()}      # type: ignore[union-attr]
    row.host, row.client_id, row.client_secret_sealed = "", "", ""
    _record(s, "yealink.disconnected")
    s.commit()
    return {"connected": False}


def _firmware(s: Session, args: List[str]) -> Dict[str, Any]:
    """The version a family of phones (the first number: 66 is the T4 S) is brought to, at night, one by one as they look for settings. Never an older one."""
    row = rps.connection(s)
    chosen = dict(row.firmware or {})
    if len(args) == 2 and args[1] == "off" and args[0] in chosen:
        del chosen[args[0]]
    elif len(args) == 2 and catalog.version(args[0]) and URL.fullmatch(args[1]):
        chosen[args[0].partition(".")[0]] = {"version": args[0], "url": args[1]}
    elif args:
        raise SystemExit(USAGE)
    if args:
        row.firmware = chosen
        _record(s, "yealink.firmware_set", firmware=chosen)
        s.commit()
    return {"firmware": chosen}
