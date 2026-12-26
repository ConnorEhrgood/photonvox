"""Which buttons each phone model has, and where (docs/PHONE-BUTTONS.md, section 1, with the source of every number). Data and small pure functions.

A `Shape` is the same for every make: blocks of keys to the left and right of a screen, and pages. The page in the web app draws a phone from it, and the rules
decide from it what fits. A model that is not here is said so, and nothing is ever sent to it.

A side module can't be seen from here: neither GDMS nor the phone system says whether one is plugged in. So a layout says it, by naming its keys."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Tuple

from app.yealink import catalog

GRANDSTREAM, YEALINK = "grandstream", "yealink"


@dataclass(frozen=True)
class Block:
    """Keys beside one screen (or a strip of paper): so many on its left, so many on its right, and so many pages of them. Counted down the left side, then
    down the right, then the next page."""
    left: int
    right: int
    pages: int = 1
    paper: bool = False             # labels are printed on a strip of paper, not shown on a screen

    @property
    def keys(self) -> int:
        return (self.left + self.right) * self.pages


@dataclass(frozen=True)
class Shape:
    vendor: str
    model: str
    main: Block
    lines: int                      # the first so many keys can be a line of the phone's own; the others can't
    screen: str = "color"           # color | mono | touch
    extra: Optional[Block] = None
    module: Optional[Block] = None  # one side module, when the phone takes any
    modules: int = 0                # how many it takes
    module_name: str = ""

    def places(self, modules: int = 0) -> List[Tuple[str, int, int]]:
        """Every key as (area, module, key), in order, with so many of its side modules."""
        out = [("main", 0, n) for n in range(1, self.main.keys + 1)]
        out += [("extra", 0, n) for n in range(1, (self.extra.keys if self.extra else 0) + 1)]
        for m in range(1, min(modules, self.modules) + 1):
            out += [("module", m, n) for n in range(1, (self.module.keys if self.module else 0) + 1)]
        return out

    def view(self) -> Dict[str, Any]:
        return asdict(self)


def _grp(number: int, left: int, right: int, lines: int, screen: str = "color", extra: Optional[Block] = None, gbx20: bool = False) -> Shape:
    """A GRP26xx: every one has four pages of its keys. A GBX20 is 20 keys and 2 pages, up to four on one phone. `lines`: where Grandstream's guide and its template
    disagree on how many keys can be a line, the smaller number."""
    return Shape(GRANDSTREAM, f"GRP{number}", Block(left, right, 4), lines, screen, extra,
                 Block(10, 10, 2) if gbx20 else None, 4 if gbx20 else 0, "GBX20" if gbx20 else "")


def _yealink(name: str, left: int, right: int, pages: int, screen: str = "color") -> Shape:
    """A Yealink, its keys and modules from its own catalog (app/yealink/catalog.py; the two sides: docs/YEALINK.md, section 5). Any key can be a line."""
    m = catalog.MODELS[name]
    return Shape(YEALINK, name, Block(left, right, pages), m.keys, screen, None, Block(10, 10, catalog.MODULE_KEYS[m.module] // 20) if m.module else None, m.modules, m.module)


YEALINKS = ([_yealink(n, 3, 2, 3, "mono") for n in ("T41S", "T42S", "T42G", "T42U")] + [_yealink(n, 5, 4, 3) for n in ("T46S", "T46G", "T46U", "T54W")]
            + [_yealink(n, 15, 14, 1, "touch") for n in ("T48S", "T48G", "T48U", "T57W")] + [_yealink(n, 4, 3, 3, "mono") for n in ("T43U", "T53", "T53W")]
            + [_yealink(n, 4, 3, 3) for n in ("T44U", "T44W")] + [_yealink(n, 2, 2, 3) for n in ("T33G", "T33P", "T34W")] + [_yealink("T40G", 3, 0, 1, "mono")]
            + [_yealink(n, 1, 1, 1, "mono") for n in ("T31", "T31G", "T31P", "T31W")])         # (a T30 and the conference phones have no keys)
MODELS: Dict[str, Shape] = {s.model: s for s in (
    _grp(2602, 2, 0, 4, "mono"),
    _grp(2603, 3, 0, 6, "mono"),
    _grp(2604, 3, 0, 6, "mono", Block(5, 5, 1, paper=True)),
    _grp(2610, 2, 0, 2),
    _grp(2611, 3, 0, 3),
    _grp(2612, 2, 2, 4),
    _grp(2613, 3, 3, 6),
    _grp(2614, 4, 0, 4, extra=Block(4, 4, 3)),
    _grp(2615, 5, 5, 5, gbx20=True),
    _grp(2616, 6, 0, 6, extra=Block(4, 4, 3)),
    _grp(2624, 4, 4, 4, gbx20=True),
    _grp(2634, 4, 4, 4, extra=Block(5, 5, 1, paper=True)),
    _grp(2636, 6, 6, 12, extra=Block(12, 12, 1, paper=True)),
    _grp(2650, 7, 7, 12, gbx20=True),
    _grp(2670, 6, 6, 12, "touch", gbx20=True),
    *YEALINKS,
)}
# "GRP2602G", "GRP2612W" and "GRP2602P" are the same phone with another network or power supply: the same keys. (GDMS says "GRP2602" for a GRP2602G anyway.)
# Anything else after the number ("Pro", "Lite") is another phone, and is not known here.
VARIANT = re.compile(r"^(GRP26[0-9]{2})(?:P|W|G)?$")


def clean(model: str) -> str:
    """The name a model's layout goes by: "GRP2612W" is "GRP2612". The model as it came when it isn't one of these."""
    name = (model or "").strip().upper()
    m = VARIANT.fullmatch(name)
    return m[1] if m else catalog.clean_model(name) if catalog.clean_model(name) in catalog.MODELS else name


def of(vendor: str, model: str) -> Optional[Shape]:
    """The shape of a phone, or None: PhotonVox doesn't know this model's buttons."""
    found = MODELS.get(clean(model))
    return found if found is not None and found.vendor == vendor else None
