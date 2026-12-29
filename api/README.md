# api: the API, the worker and the monitor

Python 3 with FastAPI, SQLAlchemy and Alembic on PostgreSQL. One image, four uses (`docker-compose.yml`): `api` serves the web app and the apps, `worker` publishes to the engines and syncs the
directory, `monitor` (`python -m app.monitor`) reads the engines and raises problems, `migrate` runs Alembic once per deploy.

| Path | What |
|---|---|
| `app/main.py`, `app/routes/` | The HTTP API, a file per area |
| `app/document/` | A phone system as a document: its model, validation, call rules, templates |
| `app/compiler/` | The document compiled into what an engine must hold |
| `app/engine/` | The only code that writes to FusionPBX: publish, drift, takeover, adding a domain, 911 read back |
| `app/gdms/`, `app/yealink/`, `app/phones/`, `app/buttons/` | Desk phones |
| `app/carrier/` | Telnyx, 911 registration, number transfers |
| `app/gateway/`, `app/devices.py` | The softphones' devices and the registry pushed to vox-gateway |
| `app/monitor/`, `app/alerts.py`, `app/dashboard.py` | Monitoring, alerts, the pane, the PhotonConsole feed |
| `app/directory/`, `app/oidc.py`, `app/access.py`, `app/roles.py` | Sign-in and who may do what |
| `app/manage.py` | The operator's command line. `python -m app.manage` lists every command |
| `alembic/versions/` | Migrations. They only add: the version before must still run on the newer schema |
| `photonid_directory_client/` | Vendored from the `photonid` repository. Never edited here |
| `scripts/` | Seeds for the development stack; `gdms_check.py`, a read-only look at GDMS |
| `tests/unit/` | Needs no database |
| `tests/api/` | Needs PostgreSQL: row-level security, tenant isolation, flows. Runs on the test host |

```bash
make test-unit                    # tests/unit, here
scripts/remote-test.sh [args]     # everything, on the test host; COVERAGE=1 adds the critical-module gate
```

**Rules**
- Every tenant-owned table has `tenant_id` and a row-level security policy from the migration that creates it. The API logs in as `vox_app`, the worker and the monitor as `vox_system`; neither owns
  the tables.
- The modules named in `tests/check_critical.py` stay at 100% branch coverage.
- After changing `requirements*.txt`, run `scripts/relock.sh` and commit the lock files; a test fails otherwise.
- Settings are in `app/config.py`; a new one goes into `.env.example` and, if it is a flag, into the list in the root README.
