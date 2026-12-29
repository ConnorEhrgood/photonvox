# agent: vox-agent

One Python file that runs on each engine beside FusionPBX and does the few things PhotonVox can't do through the database. It accepts only the operations its settings name, signed with a shared secret,
on the management network. It never takes a command, a path or SQL from the caller.

| Operation | What |
|---|---|
| `GET /v1/status` | Versions, SIP profiles, gateways, counts, and what this agent allows |
| `POST /v1/live` | A domain's registrations, channels and parked calls, now |
| `POST /v1/check` | One synthetic call of a publish's check |
| `POST /v1/door-calls` | A door station's calls since a time |
| `POST /v1/cache/delete`, `/v1/rescan`, `/v1/reloadacl` | Named cache files cleared; profiles rescanned; access lists reloaded |
| `POST /v1/backup` | A full dump of FusionPBX's database on the engine |
| `POST /v1/domain/add`, `/v1/domain/remove` | A domain PhotonVox added, managed from now on, and the undo |
| `POST /v1/sound` | A spoken greeting put into a domain's recordings |

Two secrets may sign: PhotonVox's, for whatever the engine allows, and vox-gateway's, for `live` alone.

| File | What |
|---|---|
| `vox_agent.py` | The agent. Its docstring is the reference of the operations; `VERSION` is its version |
| `CHANGES` | What each version brought |
| `install.sh` | Installs or updates it over ssh. It keeps the engine's `/etc/vox-agent.env`, checks the new version before the swap, and `--rollback` puts the one before back |
| `vox-agent.service` | The systemd unit |
| `tests/` | `cd agent && ~/.venvs/photonvox/bin/python -m pytest tests`: every line is covered, and stays so |

It uses only Python's standard library and what is on a FusionPBX host, so it installs without a package. Which operations the live engine allows: [LIVE-A.md](../docs/LIVE-A.md). Its settings:
[OPERATIONS.md](../docs/OPERATIONS.md) §3.
