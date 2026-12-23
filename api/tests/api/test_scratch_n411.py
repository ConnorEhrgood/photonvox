"""HUEPC's N11 numbers (211, 511, 611 and 811 on one switch, 411 on another; each with or without a 9; docs/ENGINE.md, "HUEPC: the N11
numbers"), proved on a scratch engine holding a copy of the customer's domain: the real operator commands (app.manage) in the order the runbook
gives them, with the calls and the table snapshots taken by engine/scratch/n411.py in between. Run only with VOX_N411_PROOF=1, from a container
on the scratch engine's closed network (engine/scratch/n411.py starts it); the test waits at each `sync` for that script to place its calls
and say go.

History first, as in November (the takeover, ten-digit numbers to HTC, the 911 address, the five hand-built routes retired): the engine is
then where live-a is. Then two ways to the same end. The runbook's way: ONE change, the 9 before every route, Emergency-911 retired and
211/511/611/811 on, 411 off (`protect ... --outside-prefix 9 --information on Emergency-911`): its dry run (twice, writing nothing; and the same
with 411 on, dry run only), protect-apply (twice), the publish (and again), the drift check; the undo (protect-unretire, republish, Connor's
one command switching Emergency-911 back on). Then the staged way, from that undone state: the 9 and the retirement alone, then 211/511/611/811
alone on top of it (dry runs, apply, publish: only the new dial plan's rows, only the eight forms), then 411 alone on top of that (its dry run,
apply, publish: only the directory dial plan's rows, only 411 and 9411), then 411 undone by publishing the version before, then the information
numbers undone the same way, and last both switches given together from the 9-only state, which must end where the two steps did. Every dump
goes to VOX_N411_OUT for the script's report, and what the runbook quotes (the number of checks, the drift's five lists) is asserted here, so a
run that shows something else fails."""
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

pytestmark = pytest.mark.skipif(os.environ.get("VOX_N411_PROOF") != "1", reason="needs the scratch engine (engine/scratch/n411.py)")

SYNC, OUT = os.environ.get("VOX_N411_SYNC", "/sync"), os.environ.get("VOX_N411_OUT", "/out")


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




INFO = ("211", "511", "611", "811")
N11 = ("211", "411", "511", "611", "811")
INFO_FORMS = {d for n in INFO for d in (n, "9" + n)}
DIR_FORMS = {"411", "9411"}
KEYS = ("changed", "missing", "extra", "hand_built_changed", "standard_changed")


def test_the_n11_numbers(client, world, monkeypatch):
    eng = create_engine(os.environ["VOX_N411_ENGINE_URL"], connect_args={"client_encoding": "utf8"})
    agent = HttpAgent(os.environ["VOX_N411_AGENT_URL"], os.environ["VOX_N411_AGENT_SECRET"])
    connect = lambda instance: (eng, agent)       # noqa: E731
    client.app.dependency_overrides[platform.get_connect] = lambda: connect
    domain, retire = os.environ["VOX_N411_DOMAIN"], os.environ["VOX_N411_RETIRE"].split("|")
    caller = "101"

    def op(*a, rc=0):
        o = io.StringIO()
        assert manage.main(list(a), io.StringIO(), o, connect) == rc
        return json.loads(o.getvalue())

    def clean_drift(name):
        drift = op("drift", world.a)
        dump(name, drift)
        assert all(drift[k] == [] for k in KEYS), drift

    def publish_ok(note, name):
        published = op("publish", world.a, note)
        assert published["state"] == "ready", published
        dump(name, published)
        assert all(c["ok"] for c in published["checks"])
        kinds = {}
        for c in published["checks"]:
            kinds.setdefault(c["kind"], []).append(c["number"])
        assert len(published["checks"]) == 17 and sorted(kinds) == ["emergency, live read", "emergency, read", "inbound", "route"], kinds       # DEPLOY.md E3
        assert sorted(kinds["emergency, live read"]) == sorted(kinds["emergency, read"]) == ["8911", "8933", "911", "933", "9911", "9933"]
        assert not [c for c in published["checks"] if any(n in c["number"] for n in N11)]                           # nothing ever calls an N11 number
        return published

    # ---- History: the takeover and the protections version, as in November (test_staging_protections.py). The post-publish read of the engine's
    # own dial plans did not exist then, and would refuse that version (Emergency-911 was still on): it is left out for this part only. ----
    live_read = service.emergency_live
    monkeypatch.setattr(service, "emergency_live", lambda *a: [])
    r = client.post("/platform/instances", headers=auth("staff"), json={
        "name": "scratch-copy", "hostname": "vox-scratch", "database_url": os.environ["VOX_N411_ENGINE_URL"], "upstreams": [],
        "own_gateways": {"htc": os.environ["VOX_N411_GATEWAY"]}, "routing": {"national": ["htc"]}, "emergency_upstream": "htc",
        "agent_url": os.environ["VOX_N411_AGENT_URL"], "agent_secret": os.environ["VOX_N411_AGENT_SECRET"]})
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

    # ---- The runbook's change: the 9, Emergency-911 retired and 211/511/611/811 on, 411 off, in one. Dry run (nothing written, the same twice),
    # apply (the same twice), publish (the same twice). The same words with 411 on are a dry run only, here and at E4 below. ----
    change = ("--outside-prefix", "9", "--information", "on", "Emergency-911")
    dry = op("protect", world.a, caller, *change)
    assert op("protect", world.a, caller, *change) == dry
    dump("change-dry-run", dry)
    assert dry["information"] == {"now": False, "after": True} and "directory_assistance" not in dry
    assert dry["blocking_the_publish"] == [] and all(e["ok"] for e in dry["emergency"]) and dry["new_dialplans"] == ["photonvox.information"]
    assert INFO_FORMS <= set(dry["forms"]["changed"]) and not DIR_FORMS & set(dry["forms"]["changed"])
    assert DIR_FORMS <= set(dry["forms"]["unchanged"]) and {"911", "933", "9911", "9933"} <= set(dry["forms"]["changed"]) | set(dry["forms"]["unchanged"])
    dry411 = op("protect", world.a, caller, *change, "--directory-assistance", "on")
    assert op("protect", world.a, caller, *change, "--directory-assistance", "on") == dry411
    dump("change-dry-run-411", dry411)
    assert dry411["directory_assistance"] == {"now": False, "after": True} and dry411["blocking_the_publish"] == [] and all(e["ok"] for e in dry411["emergency"])
    assert dry411["new_dialplans"] == ["photonvox.directory", "photonvox.information"] and (INFO_FORMS | DIR_FORMS) <= set(dry411["forms"]["changed"])
    sync("s1")                                                      # snapshot: identical to s0
    applied = op("protect-apply", world.a, *change)
    assert applied["information"] == {"was": False, "now": True} and "directory_assistance" not in applied
    assert op("protect-apply", world.a, *change) == {**applied, "outside_prefix": {**applied["outside_prefix"], "was": "9"}, "information": {"was": True, "now": True}}
    dump("change-apply", applied)
    publish_ok("911 with a 9; Emergency-911 retired; 211, 511, 611 and 811", "change-publish")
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
    publish_ok("911 with a 9; Emergency-911 retired", "stage1-publish")
    clean_drift("stage1-drift")
    v_one = op("show", world.a)["published_version"]
    sync("t1")                                                      # snapshot: the prefix alone; every form: as the earlier proof showed, no N11

    # ... then 211/511/611/811 on their own (E4): dry runs, apply, publish ...
    dry2 = op("protect", world.a, caller, "--information", "on")
    assert op("protect", world.a, caller, "--information", "on") == dry2
    dump("info-dry-run", dry2)
    assert dry2["information"] == {"now": False, "after": True} and dry2["blocking_the_publish"] == [] and all(e["ok"] for e in dry2["emergency"])
    assert set(dry2["forms"]["changed"]) == INFO_FORMS, sorted(dry2["forms"]["changed"])
    assert dry2["changed_rows"] == 0 and dry2["new_dialplans"] == ["photonvox.information"], dry2
    both_dry = op("protect", world.a, caller, "--information", "on", "--directory-assistance", "on")        # E4 with 411 on: a dry run only
    assert op("protect", world.a, caller, "--information", "on", "--directory-assistance", "on") == both_dry
    dump("info-dry-run-411", both_dry)
    assert set(both_dry["forms"]["changed"]) == INFO_FORMS | DIR_FORMS and both_dry["changed_rows"] == 0
    assert both_dry["new_dialplans"] == ["photonvox.directory", "photonvox.information"] and all(e["ok"] for e in both_dry["emergency"])
    applied2 = op("protect-apply", world.a, "--information", "on")
    assert applied2 == {"protections": True, "retire": [], "information": {"was": False, "now": True}}
    dump("info-apply", applied2)
    sync("t1b")                                                     # snapshot: nothing written by dry runs and an apply: t1's
    two = publish_ok("211, 511, 611 and 811", "info-publish")
    clean_drift("info-drift")
    v_info = op("show", world.a)["published_version"]
    sync("t2")                                                      # snapshot: t1's plus exactly the new dial plan's rows; the same as s2's; every form

    # ... then 411 alone on top of that (the later switch-on, DEPLOY.md): dry run twice, apply ...
    dry3 = op("protect", world.a, caller, "--directory-assistance", "on")
    assert op("protect", world.a, caller, "--directory-assistance", "on") == dry3
    dump("dir-dry-run", dry3)
    assert dry3["directory_assistance"] == {"now": False, "after": True} and "information" not in dry3 and dry3["blocking_the_publish"] == []
    assert set(dry3["forms"]["changed"]) == DIR_FORMS and dry3["changed_rows"] == 0 and dry3["new_dialplans"] == ["photonvox.directory"]
    assert all(e["ok"] for e in dry3["emergency"]) and dry3["new_rows"] == dry2["new_rows"]
    applied3 = op("protect-apply", world.a, "--directory-assistance", "on")
    assert applied3 == {"protections": True, "retire": [], "directory_assistance": {"was": False, "now": True}}
    dump("dir-apply", applied3)
    sync("t2b")                                                     # snapshot: nothing written by the dry runs and the apply: t2's
    publish_ok("411", "dir-publish")
    clean_drift("dir-drift")
    sync("t4")                                                      # snapshot: t2's plus exactly the directory dial plan's rows; 411 and 9411 only

    # ... 411 undone by publishing the version before it (information still on) ...
    off411 = op("republish", world.a, str(v_info), "undo: 411")
    assert off411["state"] == "ready", off411
    dump("dir-undo-republish", off411)
    clean_drift("dir-undo-drift")
    sync("t5")                                                      # snapshot: t2's but for dates; every form as at t2

    # ... and the information numbers undone the same way ----
    off = op("republish", world.a, str(v_one), "undo: 211, 511, 611 and 811")
    assert off["state"] == "ready", off
    dump("info-undo-republish", off)
    clean_drift("info-undo-drift")
    sync("t3")                                                      # snapshot: t1's but for dates; every form as at t1

    # ---- Both switches given together, from the 9-only state: the engine and every form as the two steps left them ----
    assert op("protect-apply", world.a, "--information", "on", "--directory-assistance", "on") == {
        "protections": True, "retire": [], "information": {"was": False, "now": True}, "directory_assistance": {"was": False, "now": True}}
    publish_ok("211, 511, 611, 811 and 411", "both-publish")
    clean_drift("both-drift")
    sync("t6")                                                      # snapshot: t4's; every form as at t4
    eng.dispose()
