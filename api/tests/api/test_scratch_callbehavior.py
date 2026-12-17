"""The history of the customer's engine, replayed with today's code, for the call-behavior harness (engine/scratch/callbehavior.py; docs/ENGINE.md, "The
call-behavior harness"): the takeover, ten-digit numbers to HTC, the validated 911 address and the five hand-built routes retired, as in the 911 and N11 proofs,
so the scratch engine is where live-a is when the harness places its calls. Run only with VOX_CRB_PROOF=1, from a container on the scratch engine's closed
network (engine/scratch/callbehavior.py starts it); after the history the test says `ready` and waits for the script, which places its calls, to say go."""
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

pytestmark = pytest.mark.skipif(os.environ.get("VOX_CRB_PROOF") != "1", reason="needs the scratch engine (engine/scratch/callbehavior.py)")

SYNC, OUT = os.environ.get("VOX_CRB_SYNC", "/sync"), os.environ.get("VOX_CRB_OUT", "/out")


def sync(name: str) -> None:
    """Tell the script the engine is ready for its calls, and wait for it to finish them."""
    open(f"{SYNC}/{name}.ready", "w").write(str(time.time()))
    deadline = time.time() + 3600
    while not os.path.exists(f"{SYNC}/{name}.go"):
        assert time.time() < deadline, f"the script did not answer at {name}"
        time.sleep(1)
    said = open(f"{SYNC}/{name}.go").read().strip()
    assert said == "ok", f"the script refused to go on after {name}: {said}"


def replay(client, world, monkeypatch):
    """The history, replayed with today's code (the takeover, ten-digit numbers to HTC, the validated 911 address, the five hand-built routes retired, a clean
    drift check). Returns `op` (PhotonVox's operator commands: manage.main, as JSON) and what the history found, for the test that goes on from here
    (tests/api/test_scratch_callrules.py)."""
    eng = create_engine(os.environ["VOX_CRB_ENGINE_URL"], connect_args={"client_encoding": "utf8"})
    agent = HttpAgent(os.environ["VOX_CRB_AGENT_URL"], os.environ["VOX_CRB_AGENT_SECRET"])
    connect = lambda instance: (eng, agent)       # noqa: E731
    client.app.dependency_overrides[platform.get_connect] = lambda: connect
    domain, retire = os.environ["VOX_CRB_DOMAIN"], os.environ["VOX_CRB_RETIRE"].split("|")

    def op(*a, rc=0):
        o = io.StringIO()
        assert manage.main(list(a), io.StringIO(), o, connect) == rc
        return json.loads(o.getvalue())

    # The takeover and the protections version, as in November (test_staging_protections.py). The post-publish read of the engine's own dial plans did
    # not exist then, and would refuse that version (Emergency-911 was still on): it is left out for this part only.
    monkeypatch.setattr(service, "emergency_live", lambda *a: [])
    r = client.post("/platform/instances", headers=auth("staff"), json={
        "name": "scratch-copy", "hostname": "vox-scratch", "database_url": os.environ["VOX_CRB_ENGINE_URL"], "upstreams": [],
        "own_gateways": {"htc": os.environ["VOX_CRB_GATEWAY"]}, "routing": {"national": ["htc"]}, "emergency_upstream": "htc",
        "agent_url": os.environ["VOX_CRB_AGENT_URL"], "agent_secret": os.environ["VOX_CRB_AGENT_SECRET"]})
    assert r.status_code == 201, r.text
    assert client.post(f"/platform/instances/{r.json()['id']}/adopt", headers=auth("staff"),
                       json={"tenant_id": world.a, "site_id": world.a1, "domain": domain}).status_code == 201
    taken = op("publish", world.a, "the takeover")
    assert taken["state"] == "ready"
    op("set-format", "scratch-copy", "htc=nanp10")
    loc = client.post(f"/tenants/{world.a}/sites/{world.a1}/emergency-locations", headers=auth("a-owner"),
                      json={"key": "main", "street": "1 Church St", "city": "Hickory", "state": "PA", "zip": "15340"}).json()
    assert client.post(f"/platform/emergency-locations/{loc['id']}/validate", headers=auth("staff"), json={"ok": True}).status_code == 200
    assert op("protect-apply", world.a, *retire)["retire"] == retire
    published = op("publish", world.a, "the protections version")
    assert published["state"] == "ready" and all(c["ok"] for c in published["checks"]), published
    drift = op("drift", world.a)
    assert all(drift[k] == [] for k in ("changed", "missing", "extra", "hand_built_changed", "standard_changed")), drift
    found = {"takeover": taken["state"], "protections_checks": len(published["checks"]), "protections_version": published["version"]}
    with open(f"{OUT}/history.json", "w") as f:
        json.dump(found, f)
    return op, eng, agent, found


def test_the_history_is_replayed_and_the_engine_is_where_live_a_is(client, world, monkeypatch):
    replay(client, world, monkeypatch)
    sync("ready")
