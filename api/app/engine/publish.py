"""Publishing a phone system to its engine: the order of the steps (ARCHITECTURE §5). The synthetic check, versions and undo build on this.

1. The domain exists, or is added (app/engine/domains.py: guarded, with FusionPBX's standard rows for that domain only) before anything refers
   to it. FusionPBX's own `upgrade.php --defaults`, which changes every domain on the engine, is never run.
2. One transaction writes the whole build (app/engine/writer.py): either all of it is on the engine or none of it.
3. What was written is recorded (`on_written`) as soon as the transaction commits, before anything else can fail (audit VOX-B-5): a failed cache
   clear then leaves a record that matches the engine, so putting the previous version back removes what this one added, and the secrets it
   gave new extensions are kept.
4. vox-agent clears the cache entries the build touched, so the next call reads the new configuration.
"""
from __future__ import annotations

import dataclasses
from typing import Any, Callable, Mapping, Optional, Sequence

from sqlalchemy.engine import Engine

from app.engine import domains, fusionpbx, writer
from app.engine.agent import Agent


def with_managed(target: fusionpbx.Target, previous: Sequence[Mapping[str, Any]]) -> fusionpbx.Target:
    """The target with the columns call handling wrote last time, read from the previous record: a column no longer named is put back (writer.py)."""
    managed = {f"{m['table']}:{m['uuid']}": m["managed"] for m in previous if m.get("managed")}
    return dataclasses.replace(target, managed=managed) if managed else target


def ensure_domain(engine: Engine, agent: Agent, plan: Mapping[str, Any], target: fusionpbx.Target) -> None:
    """Step 1 on its own: the domain is on the engine (added, guarded, when it is not; nothing done when it is). The service calls it before it
    puts the spoken greetings on the engine, because vox-agent takes a sound only for a domain it manages, and `domain/add` is what makes it
    managed (the first publish of a new phone system failed with HTTP 400 on /v1/sound when the greetings went first). `publish` calls it too,
    so it stays whole for every other caller."""
    with engine.connect() as conn:
        now = domains.state(conn, target.domain_uuid, plan["domain"])
    if now != "present":
        domains.add(engine, agent, target.domain_uuid, plan["domain"])


def publish(engine: Engine, agent: Agent, plan: Mapping[str, Any], target: fusionpbx.Target,
            previous: Sequence[Mapping[str, Any]] = (), on_written: Optional[Callable[[writer.Result], None]] = None) -> writer.Result:
    built = fusionpbx.build(plan, with_managed(target, previous))
    ensure_domain(engine, agent, plan, target)
    with engine.begin() as conn:
        result = writer.write(conn, built, target.domain_uuid, previous)
        if result.cache and not getattr(agent, "available", True):
            # No vox-agent on this engine (decision 32): a change FreeSWITCH would only see after its cache is cleared is not committed.
            raise RuntimeError("this instance has no vox-agent: the change needs the engine's cache cleared, so nothing was written")
    if on_written is not None:
        on_written(result)
    agent.clear_cache(result.cache)
    return result
