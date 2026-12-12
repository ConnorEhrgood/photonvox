"""Step 5's staging verification, S8 (docs/STEP5-STAGING.md): the PhotonConsole feed's usage figures against the same figures worked out
from the engine's own rows, read directly (engine/staging/step5/records.sql) with contract/console-feed/figures.py, PhotonConsole's
semantics. Standard library only; reads files, touches no host.

    python3 engine/staging/step5/usage_check.py <answer.json> <records.json> <held.json>

answer.json   one GET /integrations/console/v1/phone-systems answer (the organization's one phone system is compared)
records.json  records.sql's output: {"v_extensions": [...], "v_xml_cdr": [...]}
held.json     the organization's held numbers as PhotonVox holds them: [{"number": "+1...", "carrier": "<trunk key>"}]

The figures are worked out at the feed's own `sources.usage.collectedAt` in its `windows.timezone`, for its own trunks (`id`,
`engineGatewayId`). Prints each figure that differs (or "equal: N figures"); exit 1 when any differs or the usage source is not ok.
"""
from __future__ import annotations

import json
import pathlib
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "contract" / "console-feed"))
import figures  # noqa: E402


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def compare(answer: Dict[str, Any], records: Dict[str, Any], held: List[Dict[str, str]]) -> Tuple[int, List[str]]:
    """(how many figures were compared, a line for each that differs)."""
    usage = answer["sources"]["usage"]
    if usage["state"] != "ok":
        return 0, [f"the feed's usage source is {usage['state']!r}, not ok: nothing to compare (wait for the monitor's next usage read)"]
    [system] = answer["phoneSystems"]
    tz = system["windows"]["timezone"]
    trunks = [{"id": tr["id"], "engineGatewayId": tr["engineGatewayId"]} for tr in system["trunks"]]
    want = figures.figures({**records, "now": usage["collectedAt"], "held_numbers": held}, tz, trunks)
    pairs: List[Tuple[str, Any, Any]] = [
        ("windows.dayStart", system["windows"]["dayStart"], _iso(want["windows"]["dayStart"])),
        ("windows.monthStart", system["windows"]["monthStart"], _iso(want["windows"]["monthStart"])),
    ]
    for k in ("cdrCount7d", "enabledExtensions", "totalExtensions", "concurrentCallsPeakMonth"):
        pairs.append((f"totals.{k}", system["totals"][k], want["totals"][k]))
    fed = {x["extension"]: x["enabled"] for x in system["extensions"] if x["extension"] in want["enabled"]}
    for ext, enabled in sorted(want["enabled"].items()):
        pairs.append((f"extensions[{ext}].enabled", fed.get(ext, "(not in the feed)"), enabled))
    for tr in system["trunks"]:
        for k, v in want["trunks"][tr["id"]].items():
            pairs.append((f"trunks[{tr['id']}].{k}", tr[k], v))
    return len(pairs), [f"{name}: the feed says {got!r}, the engine's rows {exp!r}" for name, got, exp in pairs if got != exp]


def main(argv: List[str]) -> int:
    if len(argv) != 4:
        print(__doc__, file=sys.stderr)
        return 2
    answer, records, held = (json.loads(pathlib.Path(p).read_text()) for p in argv[1:])
    n, diffs = compare(answer, records, held)
    for line in diffs:
        print(line)
    if not diffs:
        print(f"equal: {n} figures")
    return 1 if diffs or n == 0 else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
