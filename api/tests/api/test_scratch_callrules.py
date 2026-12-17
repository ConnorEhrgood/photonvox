"""Call rules on the scratch engine (docs/CALL-HANDLING-PLAN.md §7; engine/scratch/callrules.py): the history replayed (tests/api/test_scratch_callbehavior.py),
then the script's commands, one at a time: read the draft, save a document and publish it for real (compiler, builder, writer, vox-agent's cache clear
on the scratch engine), read the drift check. The script places the calls between the commands. Run only with VOX_CRB_PROOF=1, from a container on the
scratch engine's closed network. The calls are the script's; this part never places one."""
from __future__ import annotations

import json
import os
import time

import pytest

from tests.api.conftest import auth
from tests.api.test_scratch_callbehavior import OUT, SYNC, replay

pytestmark = pytest.mark.skipif(os.environ.get("VOX_CRB_PROOF") != "1", reason="needs the scratch engine (engine/scratch/callrules.py)")


def wait_for(name: str, seconds: int = 3600) -> str:
    deadline = time.time() + seconds
    while not os.path.exists(f"{SYNC}/{name}"):
        assert time.time() < deadline, f"the script did not send {name}"
        time.sleep(0.5)
    return open(f"{SYNC}/{name}").read()


def test_the_scripts_commands_are_run_against_the_replayed_history(client, world, monkeypatch):
    op, eng, agent, found = replay(client, world, monkeypatch)
    a = f"/tenants/{world.a}"
    open(f"{SYNC}/ready.ready", "w").write(str(time.time()))
    n = 0
    while True:
        n += 1
        deadline = time.time() + 3600
        while not (os.path.exists(f"{SYNC}/cmd-{n}.json") or os.path.exists(f"{SYNC}/stop")):
            assert time.time() < deadline, "the script sent no command"
            time.sleep(0.3)
        if os.path.exists(f"{SYNC}/stop") and not os.path.exists(f"{SYNC}/cmd-{n}.json"):
            break
        time.sleep(0.2)
        cmd = json.loads(open(f"{SYNC}/cmd-{n}.json").read())
        try:
            if cmd["op"] == "summary":
                out = client.get(f"{a}/phone-system", headers=auth("a-owner")).json()
            elif cmd["op"] == "call-rules":
                out = client.get(f"{a}/phone-system/call-rules", headers=auth("a-owner")).json()
            elif cmd["op"] == "save":
                r = client.put(f"{a}/phone-system/draft", headers=auth("a-owner"), json={"document": cmd["document"]})
                out = {"status": r.status_code, "problems": r.json().get("problems"), "notes": r.json().get("notes"), "detail": r.json().get("detail")}
                if cmd.get("publish") and r.status_code == 200:
                    out["published"] = op("publish", world.a, cmd.get("note", "a proof"))
            elif cmd["op"] == "publish":
                out = {"published": op("publish", world.a, cmd.get("note", "a proof"))}
            elif cmd["op"] == "drift":
                out = op("drift", world.a)
            else:
                out = {"error": f"unknown command {cmd['op']}"}
        except BaseException as e:      # noqa: BLE001 - the script is told, and the test fails
            open(f"{SYNC}/cmd-{n}.done", "w").write(json.dumps({"error": f"{type(e).__name__}: {e}"}))
            raise
        open(f"{SYNC}/cmd-{n}.done", "w").write(json.dumps(out, default=str))
    open(f"{OUT}/finished", "w").write("ok")
