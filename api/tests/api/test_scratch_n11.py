"""HUEPC's N11 numbers (211, 411, 511, 611, 811, each with or without a 9; docs/ENGINE.md, "HUEPC: the N11 numbers"), proved on a scratch
engine holding a copy of the customer's domain: the real operator commands (app.manage) in the order the runbook gives them, with the calls
and the table snapshots taken by engine/scratch/n11.py in between. Run only with VOX_N11_PROOF=1, from a container on the scratch engine's
closed network (engine/scratch/n11.py starts it); the test waits at each `sync` for that script to place its calls and say go.

History first, as in November (the takeover, ten-digit numbers to HTC, the 911 address, the five hand-built routes retired): the engine is
then where live-a is. Then two ways to the same end. The runbook's way: ONE change, the 9 before every route, Emergency-911 retired and the
N11 numbers on (`protect ... --outside-prefix 9 --information on Emergency-911`): its dry run (twice, writing nothing), protect-apply (twice),
the publish (and again), the drift check; the undo (protect-unretire, republish, Connor's one command switching Emergency-911 back on).
Then the staged way, from that undone state: the 9 and the retirement alone (what the earlier proof showed), then the N11 numbers alone on top
of it (its dry run, apply, publish: only the new dial plan's rows, only the ten forms), then that one undone by publishing the version
before. Every dump goes to VOX_N11_OUT for the script's report, and what the runbook quotes (the number of checks, the drift's five lists)
is asserted here, so a run that shows something else fails."""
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

pytestmark = pytest.mark.skipif(os.environ.get("VOX_N11_PROOF") != "1", reason="needs the scratch engine (engine/scratch/n11.py)")

SYNC, OUT = os.environ.get("VOX_N11_SYNC", "/sync"), os.environ.get("VOX_N11_OUT", "/out")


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




N11 = ("211", "411", "511", "611", "811")
N11_FORMS = {d for n in N11 for d in (n, "9" + n)}
KEYS = ("changed", "missing", "extra", "hand_built_changed", "standard_changed")


def test_the_n11_numbers(client, world, monkeypatch):
    eng = create_engine(os.environ["VOX_N11_ENGINE_URL"], connect_args={"client_encoding": "utf8"})
    agent = HttpAgent(os.environ["VOX_N11_AGENT_URL"], os.environ["VOX_N11_AGENT_SECRET"])
    connect = lambda instance: (eng, agent)       # noqa: E731
    client.app.dependency_overrides[platform.get_connect] = lambda: connect
    domain, retire = os.environ["VOX_N11_DOMAIN"], os.environ["VOX_N11_RETIRE"].split("|")
    caller = "101"

    def op(*a, rc=0):
        o = io.StringIO()
        assert manage.main(list(a), io.StringIO(), o, connect) == rc
        return json.loads(o.getvalue())

    def clean_drift(name):
        drift = op("drift", world.a)
        dump(name, drift)
        assert all(drift[k] == [] for k in KEYS), drift

    # ---- History: the takeover and the protections version, as in November (test_staging_protections.py). The post-publish read of the engine's
    # own dial plans did not exist then, and would refuse that version (Emergency-911 was still on): it is left out for this part only. ----
    live_read = service.emergency_live
    monkeypatch.setattr(service, "emergency_live", lambda *a: [])
    r = client.post("/platform/instances", headers=auth("staff"), json={
        "name": "scratch-copy", "hostname": "vox-scratch", "database_url": os.environ["VOX_N11_ENGINE_URL"], "upstreams": [],
        "own_gateways": {"htc": os.environ["VOX_N11_GATEWAY"]}, "routing": {"national": ["htc"]}, "emergency_upstream": "htc",
        "agent_url": os.environ["VOX_N11_AGENT_URL"], "agent_secret": os.environ["VOX_N11_AGENT_SECRET"]})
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
    clean_drift("history-drift")
    monkeypatch.setattr(service, "emergency_live", live_read)
    sync("s0")                                                      # the engine as live-a is: snapshot, then every form's route

    # ---- The runbook's change: the 9, Emergency-911 retired and the N11 numbers on, in one. Dry run (nothing written, the same twice), apply
    # (the same twice), publish (the same twice) ----
    change = ("--outside-prefix", "9", "--information", "on", "Emergency-911")
    dry = op("protect", world.a, caller, *change)
    assert op("protect", world.a, caller, *change) == dry
    dump("change-dry-run", dry)
    assert dry["information"] == {"now": False, "after": True} and dry["blocking_the_publish"] == [] and all(e["ok"] for e in dry["emergency"])
    assert N11_FORMS <= set(dry["forms"]["changed"]) and {"911", "933", "9911", "9933"} <= set(dry["forms"]["changed"]) | set(dry["forms"]["unchanged"])
    sync("s1")                                                      # snapshot: identical to s0
    applied = op("protect-apply", world.a, *change)
    assert applied["information"] == {"was": False, "now": True}
    assert op("protect-apply", world.a, *change) == {**applied, "outside_prefix": {**applied["outside_prefix"], "was": "9"}, "information": {"was": True, "now": True}}
    dump("change-apply", applied)
    first = op("publish", world.a, "911 with a 9; Emergency-911 retired; the N11 numbers")
    assert first["state"] == "ready", first
    dump("change-publish", first)
    assert all(c["ok"] for c in first["checks"])
    kinds = {}
    for c in first["checks"]:
        kinds.setdefault(c["kind"], []).append(c["number"])
    assert len(first["checks"]) == 13 and sorted(kinds) == ["emergency, live read", "emergency, read", "inbound", "route"], kinds       # DEPLOY.md E3
    assert sorted(kinds["emergency, live read"]) == sorted(kinds["emergency, read"]) == ["911", "933", "9911", "9933"]
    assert not [c for c in first["checks"] if any(n in c["number"] for n in N11)]                               # nothing ever calls an N11 number
    clean_drift("change-drift")
    sync("s2")                                                      # snapshot: s0 to s2 is exactly the rows the dry run named; every form again
    again = op("publish", world.a, "the same again")
    assert again["state"] == "ready"
    dump("change-publish-again", again)
    sync("s3")                                                      # snapshot: identical to s2

    # ---- The undo: protect-unretire, the protections version again, Connor's one command switching Emergency-911 on ----
    back = op("protect-unretire", world.a, "Emergency-911")
    dump("undo-unretire", back)
    undone = op("republish", world.a, str(protected), "undo: the version before the change")
    assert undone["state"] == "ready", undone
    dump("undo-republish", undone)
    sync("d1")                                                      # the script runs the one command (docs/DEPLOY.md) on the engine
    clean_drift("undo-drift")
    sync("s4")                                                      # snapshot: s0's, but for dates; every form as before; N11 and 9911 reach nothing

    # ---- The staged way, from there: the 9 and the retirement alone ... ----
    stage1 = ("--outside-prefix", "9", "Emergency-911")
    assert op("protect-apply", world.a, *stage1)["retire"] == ["Emergency-911"]
    one = op("publish", world.a, "911 with a 9; Emergency-911 retired")
    assert one["state"] == "ready" and all(c["ok"] for c in one["checks"]) and len(one["checks"]) == 13, one
    dump("stage1-publish", one)
    clean_drift("stage1-drift")
    v_one = op("show", world.a)["published_version"]
    sync("t1")                                                      # snapshot: the prefix alone; every form: as the earlier proof showed, no N11

    # ... then the N11 numbers on their own: a dry run, apply, publish ...
    dry2 = op("protect", world.a, caller, "--information", "on")
    assert op("protect", world.a, caller, "--information", "on") == dry2
    dump("info-dry-run", dry2)
    assert dry2["information"] == {"now": False, "after": True} and dry2["blocking_the_publish"] == [] and all(e["ok"] for e in dry2["emergency"])
    assert set(dry2["forms"]["changed"]) == N11_FORMS, sorted(dry2["forms"]["changed"])
    assert dry2["changed_rows"] == 0 and dry2["new_dialplans"] == ["photonvox.information"], dry2
    applied2 = op("protect-apply", world.a, "--information", "on")
    assert applied2 == {"protections": True, "retire": [], "information": {"was": False, "now": True}}
    dump("info-apply", applied2)
    sync("t1b")                                                     # snapshot: nothing written by a dry run and an apply: t1's
    two = op("publish", world.a, "the N11 numbers")
    assert two["state"] == "ready" and all(c["ok"] for c in two["checks"]) and len(two["checks"]) == 13, two
    dump("info-publish", two)
    clean_drift("info-drift")
    sync("t2")                                                      # snapshot: t1's plus exactly the new dial plan's rows; the same as s2's; every form

    # ... and that one undone by publishing the version before it ----
    off = op("republish", world.a, str(v_one), "undo: the N11 numbers")
    assert off["state"] == "ready", off
    dump("info-undo-republish", off)
    clean_drift("info-undo-drift")
    sync("t3")                                                      # snapshot: t1's but for dates; every form as at t1
    eng.dispose()
