"""The Yealink phones PhotonVox knows: how many keys and accounts each has, which key module fits it, and which firmware it needs before Yealink's
redirect service (RPS) will answer it. A data table and a few pure functions; the sources of every column are in docs/YEALINK.md, section 2.

A phone that is not in the table still works: it gets its line, its settings and no keys beyond the first, and the page says that PhotonVox doesn't
know the model. A cordless base is refused when it is added: it holds several people's handsets, which a phone in PhotonVox can't say yet.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

# Yealink's MAC prefixes in the IEEE registry (MA-L, read 2026-12-23; none in MA-M or MA-S).
OUIS = ("001565", "249AD8", "3497D7", "44DBD2", "644F56", "805E0C", "805EC0", "B061A9", "C4FC22", "EC1DA9", "F01653")
MODULE_KEYS = {"EXP40": 40, "EXP43": 60, "EXP50": 60}         # over all its pages, of 20 keys each
Version = Tuple[int, ...]


@dataclass(frozen=True)
class Model:
    name: str
    keys: int                       # programmable line keys, the first of which is the phone's own line
    accounts: int                   # SIP accounts it can hold: PhotonVox uses the first and switches the others off
    page: int                       # how many of its keys it shows at a time (the others are on its second and third page)
    module: str = ""                # the key module that fits it, and how many
    modules: int = 0
    rps_from: str = ""              # Yealink's redirect service answers it from this firmware on ("": no limit published; "none": not any more)
    kind: str = "desk"              # desk | conference


def _table(*rows: Model) -> Dict[str, Model]:
    return {m.name: m for m in rows}


MODELS = _table(
    # The T4 S series: what most offices with a Yealink of some years have. Not sold since 2022-03-31.
    Model("T41S", 15, 6, 5, rps_from="66.84.0.121"),
    Model("T42S", 15, 12, 5, rps_from="66.84.0.121"),
    Model("T46S", 27, 16, 9, "EXP40", 6, rps_from="66.84.0.121"),
    Model("T48S", 29, 16, 29, "EXP40", 6, rps_from="66.84.0.121"),
    # Before it (support has ended).
    Model("T40G", 3, 3, 3, rps_from="76.84.0.121"),
    Model("T42G", 15, 12, 5, rps_from="none"),
    Model("T46G", 27, 16, 9, "EXP40", 6, rps_from="none"),
    Model("T48G", 29, 16, 29, "EXP40", 6, rps_from="none"),
    # The T4 U series.
    Model("T42U", 15, 12, 5),
    Model("T43U", 21, 12, 7, "EXP43", 3),
    Model("T44U", 21, 12, 7, "EXP43", 3),
    Model("T44W", 21, 12, 7, "EXP43", 3),
    Model("T46U", 27, 16, 9, "EXP43", 3),
    Model("T48U", 29, 16, 29, "EXP43", 3),
    # The T5 series.
    Model("T53", 21, 12, 7, "EXP50", 3, rps_from="96.84.0.12"),
    Model("T53W", 21, 12, 7, "EXP50", 3, rps_from="96.84.0.12"),
    Model("T54W", 27, 16, 9, "EXP50", 3, rps_from="96.84.0.12"),
    Model("T57W", 29, 16, 29, "EXP50", 3, rps_from="96.84.0.12"),
    # The T3 series.
    Model("T30", 0, 1, 0),
    Model("T30P", 0, 1, 0),
    Model("T31", 2, 2, 2),
    Model("T31G", 2, 2, 2),
    Model("T31P", 2, 2, 2),
    Model("T31W", 2, 2, 2),
    Model("T33G", 12, 4, 4),
    Model("T33P", 12, 4, 4),
    Model("T34W", 12, 4, 4),
    # Conference phones: one line and no keys.
    Model("CP920", 0, 1, 0, rps_from="78.84.0.121", kind="conference"),
    Model("CP925", 0, 1, 0, kind="conference"),
    Model("CP960", 0, 1, 0, rps_from="73.84.0.37", kind="conference"),
    Model("CP965", 0, 1, 0, kind="conference"),
)
# Older phones the redirect service doesn't answer in any version (docs/YEALINK.md, section 2.3), and that aren't in the table for another reason.
NO_REDIRECT = ("T19P", "T20P", "T22P", "T26P", "T27P", "T28P", "T32G", "T38G", "T41P", "T49G", "T52S", "T54S", "CP860")
DECT = re.compile(r"^(W[5-9]\d|W[5-9]\dB|W[5-9]\dDM|W[5-9]\dP|AX\d\d[A-Z]?)$")
UNKNOWN = Model("", 1, 16, 1)
MODEL_NAME = re.compile(r"^[A-Z]{1,3}[0-9]{2,3}[A-Z]{0,2}$")
VERSION = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
# "Yealink SIP-T46S 66.86.0.15 00:15:65:26:7d:b9": the model, the firmware and, on some, its MAC with or without colons (one space or two).
AGENT = re.compile(r"^Yealink\s+(?:SIP[- ])?(?P<model>[A-Za-z]{1,3}-?\d{2,3}[A-Za-z]{0,2})\s+(?P<firmware>\d{1,3}(?:\.\d{1,3}){3})"
                   r"(?:\s+(?P<mac>(?:[0-9A-Fa-f]{2}:?){6}))?\s*$")


@dataclass(frozen=True)
class Agent:
    """What a phone calls itself when it fetches a file. Never proof of anything: anybody can send it."""
    model: str = ""
    firmware: str = ""
    mac: str = ""


def is_yealink(mac: str) -> bool:
    return mac[:6] in OUIS


def clean_model(raw: str) -> str:
    """A model as the table names it ("SIP-T46S", "t46s" and "Yealink T46S" are "T46S"), or "" when it doesn't read like one."""
    name = re.sub(r"^(YEALINK)?[ -]*(SIP)?[ -]*", "", (raw or "").strip().upper()).replace("-", "")
    return name if MODEL_NAME.fullmatch(name) else ""


def read_agent(agent: str) -> Agent:
    m = AGENT.match((agent or "")[:200].strip())
    if m is None:
        return Agent()
    return Agent(clean_model(m["model"]), m["firmware"], (m["mac"] or "").replace(":", "").upper())


def of(model: str) -> Model:
    return MODELS.get(clean_model(model), UNKNOWN)


def is_dect(model: str) -> bool:
    return DECT.fullmatch(clean_model(model)) is not None


def version(raw: str) -> Optional[Version]:
    return tuple(int(x) for x in raw.split(".")) if VERSION.fullmatch(raw or "") else None


def newer(wanted: str, has: str) -> bool:
    """Whether `wanted` is a later version than `has` of the same family (the first number: phones of one family load the same file, and no other): the
    only case in which a phone is told to load it."""
    w, h = version(wanted), version(has)
    return w is not None and h is not None and w[0] == h[0] and w > h


def redirect_problem(model: str, firmware: str) -> str:
    """Why this phone would be lost after a factory reset, in a sentence, or "": Yealink's redirect service has not answered older firmware since
    2025-10-01 (docs/YEALINK.md, section 2.3), and a phone that was reset asks nobody else where its settings are."""
    needs = "none" if clean_model(model) in NO_REDIRECT else of(model).rps_from
    if needs == "none":
        return "Yealink's redirect service no longer answers this model. After a factory reset, its address has to be typed in by hand."
    has, least = version(firmware), version(needs)
    if has is not None and least is not None and has[0] == least[0] and has < least:
        return f"Its firmware ({firmware}) is too old for Yealink's redirect service. Update it before it is ever reset: after a reset it would not find its settings."
    return ""
