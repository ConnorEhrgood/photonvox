"""HUEPC's 911 with a 9 and the retired Emergency-911 (docs/ENGINE.md, "HUEPC: 911 with a 9"), proved on a scratch engine holding a copy of the
customer's domain: the real operator commands (app.manage) in the order the runbook gives them, with the calls and the table snapshots taken by
engine/scratch/prefix911.py in between. Run only with VOX_P911_PROOF=1, from a container on the scratch engine's closed network
(engine/scratch/prefix911.py starts it); the test waits at each `sync` for that script to place its calls and say go.

History first, as in November (the takeover, ten-digit numbers to HTC, the 911 address, the five hand-built routes retired): the engine is
then where live-a is. Then the change set: its dry run (twice, writing nothing), protect-apply (twice), the publish (and again), the drift
check; the undo (protect-unretire, republish, Connor's one command switching Emergency-911 back on); the change set without the retirement,
which the post-publish read must refuse; and the change set once more. Every dump goes to VOX_P911_OUT for the script's report."""
from __future__ import annotations

import io
import json
import os
import time

import pytest
from sqlalchemy import create_engine

from app import manage
from app.engine import service
from app.engine.agent import HttpAgent
from app.routes import platform
from tests.api.conftest import auth

pytestmark = pytest.mark.skipif(os.environ.get("VOX_P911_PROOF") != "1", reason="needs the scratch engine (engine/scratch/prefix911.py)")

SYNC, OUT = os.environ.get("VOX_P911_SYNC", "/sync"), os.environ.get("VOX_P911_OUT", "/out")


def sync(name: str) -> None:
    """Tell the script the engine is ready for its calls and snapshots at this point, and wait for it to finish them."""
    open(f"{SYNC}/{name}.ready", "w").write(str(time.time()))
    deadline = time.time() + 3600
    while not os.path.exists(f"{SYNC}/{name}.go"):
        assert time.time() < deadline, f"the script did not answer at {name}"
        time.sleep(1)
    said = open(f"{SYNC}/{name}.go").read().strip()
    assert said == "ok", f"the script refused to go on after {name}: {said}"


def dump(name: str, obj) -> None:
    with open(f"{OUT}/{name}.json", "w") as f:
        json.dump(obj, f, indent=1, sort_keys=True, default=str)


def test_911_with_a_nine_and_emergency_911_retired(client, world, monkeypatch):
    eng = create_engine(os.environ["VOX_P911_ENGINE_URL"], connect_args={"client_encoding": "utf8"})
    agent = HttpAgent(os.environ["VOX_P911_AGENT_URL"], os.environ["VOX_P911_AGENT_SECRET"])
    connect = lambda instance: (eng, agent)       # noqa: E731
    client.app.dependency_overrides[platform.get_connect] = lambda: connect
    domain, retire = os.environ["VOX_P911_DOMAIN"], os.environ["VOX_P911_RETIRE"].split("|")
    caller = "101"

    def op(*a, rc=0):
        o = io.StringIO()
        assert manage.main(list(a), io.StringIO(), o, connect) == rc
        return json.loads(o.getvalue())

    # ---- History: the takeover and the protections version, as in November (test_staging_protections.py). The post-publish read of the engine's
    # own dial plans did not exist then, and would refuse that version (Emergency-911 was still on): it is left out for this part only. ----
    live_read = service.emergency_live
    monkeypatch.setattr(service, "emergency_live", lambda eng_, plan_, t_: [])
    r = client.post("/platform/instances", headers=auth("staff"), json={
        "name": "scratch-copy", "hostname": "vox-scratch", "database_url": os.environ["VOX_P911_ENGINE_URL"], "upstreams": [],
        "own_gateways": {"htc": os.environ["VOX_P911_GATEWAY"]}, "routing": {"national": ["htc"]}, "emergency_upstream": "htc",
        "agent_url": os.environ["VOX_P911_AGENT_URL"], "agent_secret": os.environ["VOX_P911_AGENT_SECRET"]})
    assert r.status_code == 201, r.text
    assert client.post(f"/platform/instances/{r.json()['id']}/adopt", headers=auth("staff"),
                       json={"tenant_id": world.a, "site_id": world.a1, "domain": domain}).status_code == 201
    assert op("publish", world.a, "the takeover")["state"] == "ready"
    op("set-format", "scratch-copy", "htc=nanp10")
    loc = client.post(f"/tenants/{world.a}/sites/{world.a1}/emergency-locations", headers=auth("a-owner"),
                      json={"key": "main", "street": "1 Church St", "city": "Hickory", "state": "PA", "zip": "15340"}).json()
    assert client.post(f"/platform/emergency-locations/{loc['id']}/validate", headers=auth("staff"), json={"ok": True}).status_code == 200
    assert op("protect-apply", world.a, *retire)["retire"] == retire
    published = op("publish", world.a, "the protections version")
    assert published["state"] == "ready" and all(c["ok"] for c in published["checks"]), published
    protected = published["version"]
    dump("history-protections-checks", published["checks"])
    assert op("drift", world.a)["changed"] == []
    monkeypatch.setattr(service, "emergency_live", live_read)
    sync("s0")                                                      # the engine as live-a is: snapshot, then every form's route

    # ---- The change set: the dry run (nothing written, the same twice), apply (the same twice), publish (the same twice) ----
    change = ("--outside-prefix", "9", "Emergency-911")
    dry = op("protect", world.a, caller, *change)
    assert op("protect", world.a, caller, *change) == dry
    dump("change-dry-run", dry)
    sync("s1")                                                      # snapshot: identical to s0
    applied = op("protect-apply", world.a, *change)
    assert op("protect-apply", world.a, *change) == {**applied, "outside_prefix": {**applied["outside_prefix"], "was": "9"}}      # the same draft
    dump("change-apply", applied)
    first = op("publish", world.a, "911 with a 9; Emergency-911 retired")
    assert first["state"] == "ready", first
    dump("change-publish", first)
    assert all(c["ok"] for c in first["checks"])
    drift = op("drift", world.a)
    dump("change-drift", drift)
    assert drift["changed"] == [] and drift["missing"] == [] and drift["hand_built_changed"] == []
    sync("s2")                                                      # snapshot: s0 to s2 is exactly the rows the dry run named; every form again
    again = op("publish", world.a, "the same again")
    assert again["state"] == "ready"
    dump("change-publish-again", again)
    sync("s3")                                                      # snapshot: identical to s2

    # ---- The undo: protect-unretire, the protections version again, Connor's one command switching Emergency-911 on ----
    back = op("protect-unretire", world.a, "Emergency-911")
    dump("undo-unretire", back)
    undone = op("republish", world.a, str(protected), "undo: the version before 911 with a 9")
    assert undone["state"] == "ready", undone
    dump("undo-republish", undone)
    sync("d1")                                                      # the script runs the one command (docs/DEPLOY.md) on the engine
    drift = op("drift", world.a)
    dump("undo-drift", drift)
    assert drift["changed"] == [] and drift["missing"] == [] and drift["hand_built_changed"] == []
    sync("s4")                                                      # snapshot: s0's, but for dates; every form as before; 9911 reaches nothing

    # ---- The refusal: the prefix without the retirement. The post-publish read must see Emergency-911 and fail the publish ----
    dry = op("protect", world.a, caller, "--outside-prefix", "9")
    dump("refused-dry-run", dry)
    assert not all(e["ok"] for e in dry["emergency"]), dry["emergency"]
    op("protect-apply", world.a, "--outside-prefix", "9")
    failed = op("publish", world.a, "911 with a 9, Emergency-911 left on")
    dump("refused-publish", failed)
    assert failed["state"] == "failed" and "checks failed" in failed["error"], failed
    sync("f1")                                                      # snapshot: still s4's (the previous version put back); calls as before

    # ---- Once more, properly ----
    assert op("protect-apply", world.a, *change)["retire"] == ["Emergency-911"]
    last = op("publish", world.a, "911 with a 9; Emergency-911 retired (again)")
    assert last["state"] == "ready" and all(c["ok"] for c in last["checks"]), last
    dump("again-publish", last)
    assert op("drift", world.a)["changed"] == []
    sync("s6")                                                      # snapshot: s2's, but for dates; every form as after
    eng.dispose()
