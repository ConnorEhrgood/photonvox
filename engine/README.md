# engine: scripts for the FusionPBX engines

Everything that prepares, changes or proves a FusionPBX/FreeSWITCH engine. What an engine is and what each proof showed: [ENGINE.md](../docs/ENGINE.md).

| Folder | What | Runs |
|---|---|---|
| `live/` | Changes for the live engine: database roles (`gate-*`), firewall, the `apps` profile, backup and restore, switch upgrades. Most take `check`, `apply` and `undo` | **On the live engine, only by a runbook in [DEPLOY.md](../docs/DEPLOY.md) or [ENGINE-UPGRADE.md](../docs/ENGINE-UPGRADE.md), each command approved by the owner** |
| `live/chat-off/` | [ENGINE-CHAT-OFF.md](../docs/ENGINE-CHAT-OFF.md)'s files | the same |
| `staging/` | Building the staging engine and proving publishes, softphone calls and the monitor on it | Against staging |
| `scratch/` | A throwaway engine in Docker, for proofs on a copy of a customer's domain | On the test host |
| `coturn/` | The TURN server's build, installer and configuration | On an engine |
| `telnyx/` | Telnyx's side of the trunk, made through its API | From the operator's machine; `check` is the reading half |
| `spike/` | The prototype behind [SPIKES.md](../docs/SPIKES.md) §1. Not product code | |
| `tests/` | The scripts against a fake engine and a throwaway PostgreSQL | Here |

`apps_profile.py` renders the softphones' SIP profile; `site_limit.py` is a rule nothing uses yet ([PHONE-PLACE.md](../docs/PHONE-PLACE.md)).

```bash
~/.venvs/photonvox/bin/python -m pytest engine/tests -q      # several minutes; no host is reached
```

**`live/*.env` and `live/coturn-live.conf`** are copies of what was installed, from records; they were not read back from the engine. They hold no secret. On the engine: never `sofia profile … restart` (it
hung an engine once), never `hupall`, never a call to 911, 988 or an N11 code.
