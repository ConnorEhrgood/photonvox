# sim: the demo organization's phones and calls

Registers the demo's phones on the staging engine and places a business day's calls among them, so that the demo organization looks alive. Numbers only from (412) 555-0100 to 0199; it refuses to make
an emergency or service call. Design: [DEMO.md](../docs/DEMO.md).

| File | What |
|---|---|
| `traffic.py` | When calls happen, what kind, who answers. Deterministic for a day |
| `backfill.py` | The past 35 days as call records |
| `scenarios.py`, `scheduler.py` | The live calls, through SIPp |
| `docker-compose.yml`, `Dockerfile` | The simulator's containers |

`scripts/demo-sim.sh` ships it to the test host and starts, resets and removes it. **Production's demo organization runs on it:** stopping it empties the demo.
Tests: `~/.venvs/photonvox/bin/python -m pytest sim/tests`.
