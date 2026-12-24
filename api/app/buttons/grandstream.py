"""One phone's buttons, written as a Grandstream GRP26xx's settings and handed to it through GDMS (docs/PHONE-BUTTONS.md, section 1). CRITICAL module (100% branch
coverage). Pure but for `Gdms`, which makes the calls (app/gdms/client.py).

The parameter numbers are Grandstream's own, from its configuration templates of 2026-12-15 (GRP260x 1.0.7.74, GRP26xx 1.0.15.23), pinned in
contract/gdms/grandstream-keys.json, which a test compares with `parameters`.

**What is sent, and nothing more** (`ALLOWED`): every key of the phone, and four settings that the keys need:
- P8369 = 2, "account mode": one line key holds several calls. In the other mode, which a GRP2602 comes in, "the amount of VPKs will be the amount of lines you can have": a
  phone whose other keys became lamps could then not make a second call, to 911 for one, while the first is on hold.
- P6752 / P1347, how a press on a ringing colleague answers for them. Without a pickup code on the phone system it is switched off (2): then the press calls them. Left at its
  default the phone dials `**101`, which PhotonVox's phone systems don't know.
- P8374 = 1, the phone does not show WHO a watched colleague is talking to.
Nothing about dialing, the line's account, the keypad or emergency numbers is ever in the file.

**Every key is written, also the empty ones.** "Even if a Dynamic VPK has mode set to None, it should be added in sequence. Skipping one will remove everything after that VPK"
(the template). And what was on a key before would stay. So the file replaces all the phone's buttons, and that is why somebody has to say so for each phone.
"""
from __future__ import annotations

import re
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape

from app.buttons import rules
from app.buttons.rules import Engine, Key
from app.buttons.shapes import GRANDSTREAM, Shape

Setting = Tuple[str, str]
MODES: Dict[str, int] = {"none": -1, "dial": 0, "page": 0, "watch": 1, "voicemail": 6, "transfer": 8, "intercom": 10, "park": 16, "line": 31}
# The physical keys on a phone's body (GRP2604, 2614, 2616, 2634, 2636), 1 to 24: their mode; account, label and value are the three after ACCOUNT's number.
_BODY_MODE = (323, 324, 325, 326, 327, 328, 329, 353, 357, 361, 365, 369, 373, 377, 381, 385, 389, 393, 1440, 1444, 1448, 1452, 1456, 1460)
_BODY_ACCOUNT = (301, 304, 307, 310, 313, 316, 319, 354, 358, 362, 366, 370, 374, 378, 382, 386, 390, 394, 1441, 1445, 1449, 1453, 1457, 1461)
MODULE_KEYS = 40                            # a GBX20: 20 keys, two pages
PICKUP_CODE = "**"
FIXED: Tuple[str, ...] = ("P8369", "P6752", "P1347", "P8374")


def parameters(area: str, module: int, n: int) -> Tuple[int, int, int, int]:
    """The four parameter numbers of one key: mode, account, label ("Description") and value."""
    if area == "extra":
        a = _BODY_ACCOUNT[n - 1]
        return _BODY_MODE[n - 1], a, a + 1, a + 2
    if area == "module":
        first = 23000 + 5 * ((module - 1) * MODULE_KEYS + n - 1)
        return first, first + 1, first + 2, first + 3
    if n <= 6:
        return 1361 + 2 * n, 1362 + 2 * n, 1463 + 2 * n, 1464 + 2 * n
    first = 23800 + 4 * (n - 7) if n <= 48 else 33800 + 4 * (n - 49)
    return first, first + 1, first + 2, first + 3


def _every() -> FrozenSet[str]:
    spots = ([("main", 0, n) for n in range(1, 57)] + [("extra", 0, n) for n in range(1, 25)]
             + [("module", m, n) for m in range(1, 5) for n in range(1, MODULE_KEYS + 1)])
    return frozenset(f"P{p}" for s in spots for p in parameters(*s))


ALLOWED: FrozenSet[str] = _every() | frozenset(FIXED)


def settings(shape: Shape, keys: Sequence[Key], engine: Engine, clear_modules: int = 0) -> List[Setting]:
    """Every setting of the file, in order. `clear_modules`: side modules that had buttons from here before, so that they are emptied."""
    rules.guard(keys)
    given = {(k.area, k.module, k.n): k for k in keys}
    modules = max([k.module for k in keys] + [clear_modules])
    out: List[Setting] = [("P8369", "2"), ("P6752", "1" if engine.pickup else "2")] + ([("P1347", PICKUP_CODE)] if engine.pickup else []) + [("P8374", "1")]
    for spot in shape.places(modules):
        k = given.get(spot) or Key(*spot, "none")
        mode, account, label, value = parameters(*spot)
        dials = f"park+*{k.value}" if k.kind == "park" else k.value       # the phone asks for the place's lamp under the name the phone system gives it
        out += [(f"P{mode}", str(MODES[k.kind])), (f"P{account}", "0"), (f"P{label}", k.label), (f"P{value}", dials)]
    if any(p not in ALLOWED for p, _v in out):
        raise ValueError("a setting that is not a button's")
    return out


def build_xml(mac: str, values: Sequence[Setting]) -> bytes:
    """The file GDMS is sent, in the form proven on the real one for a paging speaker (app/phones/paging.py)."""
    bare = re.sub("[:-]", "", mac).upper()
    body = "".join(f"<{p}>{escape(v)}</{p}>" for p, v in values)
    return (f'<?xml version="1.0" encoding="UTF-8"?><gs_provision version="1"><mac>{bare}</mac><config version="1">{body}</config></gs_provision>').encode("utf-8")


# What a phone says of its line while it is not free (GDMS, `device/account/status`). A phone may restart when its settings change, which would end the call.
FREE = ("", "idle")


class Gdms:
    """Grandstream's phones through GDMS (service.Writer)."""
    vendor = GRANDSTREAM

    def __init__(self, client: Any) -> None:
        self.client = client

    def look(self, mac: str) -> Optional[Dict[str, Any]]:
        """`{online, current, since}`: whether GDMS sees the phone, whether it has all its settings, and when it last took some. None: GDMS doesn't have the phone."""
        bare = re.sub("[:-]", "", mac).upper()
        row = next((d for d in self.client.device_list(mac) if re.sub("[:-]", "", str(d.get("mac", ""))).upper() == bare), None)
        if row is None:
            return None
        return {"online": row.get("status") == 1, "current": row.get("isSynchronized") == 1, "since": str(row.get("lastTime") or "")}

    def on_call(self, mac: str) -> bool:
        lines = self.client.account_status(mac).get("sipAccountInfoList") or []
        return any(str(line.get("callStatus") or "").strip().lower() not in FREE for line in lines)

    def send(self, mac: str, shape: Shape, keys: Sequence[Key], engine: Engine, clear_modules: int) -> None:
        self.client.config_xml(mac, build_xml(mac, settings(shape, keys, engine, clear_modules)), apply=True)
