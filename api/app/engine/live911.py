"""The read of the engine's own dial plans that guards 911 on an adopted, protected domain (docs/ENGINE.md, "HUEPC: 911 with a 9").

`compare.emergency_live` evaluates 911 and 933 against dial plan rows. This module gets the rows: the engine's as they are now (`read`, the
check after a publish), or as they will be once a build is written (`written`, then `read`: the check before it, so a version that would
leave 911 with a dial plan other than PhotonVox's emergency route is refused with the engine untouched). The hand-built dial plans and the
engine's global ones are in the engine's rows, which the plan alone cannot show.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from sqlalchemy.engine import Engine

from app.engine import compare, fusionpbx

Written = Tuple[fusionpbx.Build, Set[Tuple[str, str]]]


def written(plan: Mapping[str, Any], target: fusionpbx.Target, previous: Sequence[Mapping[str, Any]]) -> Written:
    """What a publish of this plan would write: the build, and the (table, id) pairs the previous publish recorded (`previous`, the manifest)
    that the build no longer has, which the write deletes. Writes nothing."""
    built = fusionpbx.build(plan, target)       # without the previous record's put-backs (publish.with_managed): they touch only extension call-handling columns, never the 911 routes
    now = {(table, str(r[fusionpbx.KEYS[table]])) for table in fusionpbx.TABLES for r in built.rows[table]}
    return built, {(m["table"], m["uuid"]) for m in previous} - now


def read(eng: Engine, plan: Mapping[str, Any], target: fusionpbx.Target, after: Optional[Written] = None) -> List[Dict[str, Any]]:
    """911 and 933 as the engine's own dial plans take them (compare.emergency_live), from the engine as it is now, or with `after` (`written`)
    as it will be once that is written: the rows of the build over the engine's, the deleted ones gone."""
    from app.engine import takeover            # imported late: takeover imports the service, which imports this module
    with eng.connect() as conn:
        export = takeover.read_domain(conn, plan["domain"])
    rows: Dict[str, Dict[str, Any]] = dict(compare.live_rows(export))
    if after is not None:
        built, gone = after
        for table, uid in gone:
            rows.pop(f"{table}:{uid}", None)
        for table in fusionpbx.TABLES:
            for r in built.rows[table]:
                key = f"{table}:{r[fusionpbx.KEYS[table]]}"
                rows[key] = {**rows.get(key, {}), **r}
    return compare.emergency_live(rows, target.domain_uuid, plan["domain"], plan, target.gateways)
