# PhotonVox: development

## Where things run

| What | Where | How |
|---|---|---|
| API pure-logic tests | the runner | `~/.venvs/photonvox` (`python3 -m venv ~/.venvs/photonvox && ~/.venvs/photonvox/bin/pip install -r api/requirements-dev.txt`), then `cd api && ~/.venvs/photonvox/bin/python -m pytest tests/unit` |
| API full suite (needs Postgres) | LXC 800 | `scripts/remote-test.sh [pytest args]`; `COVERAGE=1` adds branch coverage and the critical-module check. Folder `/root/vox-test/suite`, Compose project `photonvox-test` (both can be changed: below), taken down after each run |
| The whole stack | LXC 800 | `scripts/smoke-stack.sh`: builds `docker-compose.yml` (the web image from the repo root, as in production) and boots it as project `photonvox-test-smoke` in `/root/vox-test/smoke`, checks the API and that the web answers on 8080, removes everything it made |
| vox-gateway (Go) | the runner | `make test-gateway`: Go **1.27.4** at `~/.local/go` (the suite's pin; anything else is refused, and `GOTOOLCHAIN=local` stops Go fetching another), `go vet`, the tests under `-race` with coverage, then `gateway/scripts/cover-gate.sh` (100% of statements on the packages it lists) |
| `@photonvox/calling` | the runner | `make test-calling`: `npm ci` in `packages/calling` if needed, `tsc` twice (`tsconfig.core.json`: no DOM; `tsconfig.web.json`: with the DOM), `vitest run --coverage` |
| Web | the runner | `cd web && npm ci`, `npx vitest run`, `npx tsc --noEmit -p tsconfig.app.json`, `npm run dev` (port **5183**). The web app reads `@photonvox/calling` from `packages/calling/src` through aliases (`vite.config.ts`, `vitest.config.ts`, `tsconfig.app.json` `paths`); its image builds from the repo root (`web/Dockerfile`, root `.dockerignore`) |
| Screenshots | the runner | `cd web && node scripts/screenshots.mjs [name]`: every page at 1440×900, 820×1180 and 390×844 into `web/screenshots/` (git-ignored), then look at them |
| Everything | | `scripts/test-all.sh [--no-api] [--smoke]` |

Dev ports: web **5183**, API **8113** (taken by nobody else: 5175, 5180–5182 and 8110–8112 are other agents').

## LXC 800 is shared

Its disk is small and d2 and d3 use it too. Never `docker system prune` or prune images globally. The test image `<project>-tests` (about
630 MB, mostly layers every project shares) is kept between runs to make them quick; remove it when you stop for a while:
`ssh lxc800 docker image rm photonvox-test-tests` (and any `photonvox-test-<name>-tests`) and `rm -rf /root/vox-test`. The smoke script removes
its own images every time.

**Runs side by side.** `scripts/remote-test.sh` and `scripts/smoke-stack.sh` take two settings, so several agents can use LXC 800 at once:

| Setting | Rule | Default |
|---|---|---|
| `VOX_TEST_DIR` | A folder under `/root/vox-test/` (letters, digits, `.`, `_`, `-`; no `..`). It is replaced at the start of a run. | `/root/vox-test/suite` (tests), `/root/vox-test/smoke` (smoke) |
| `VOX_TEST_PROJECT` | Matches `^photonvox-test(-[a-z0-9]+)?$`. It names the Compose project, the containers, network and volumes, the uploads in `/tmp`, the systemd unit, the test image (`<project>-tests`) and, for the smoke, the image tag (`IMAGE_TAG`) and the ports. | `photonvox-test` (tests), `photonvox-test-smoke` (smoke) |

Anything else is refused before the runner reaches LXC 800 (`scripts/tests/test_lxc800_guards.sh`). Give each concurrent run its own folder
and project, e.g. for A1's package P4: `VOX_TEST_DIR=/root/vox-test/p4 VOX_TEST_PROJECT=photonvox-test-p4 scripts/remote-test.sh`. A test run
and a smoke run must not use the same project at the same time. The smoke's ports come from the project's name (API 18200–19198, web the
next port) and are checked free before it starts.

## The shell and the directory client are vendored

- `web/src/shell/` comes from photon-ui: `node ~/projects/photon-ui/scripts/sync-vendored.mjs web/src` (never edit it here).
- `api/photonid_directory_client/` comes from `photonid/directory/client` (see its `VENDORED.md`); `tests/unit/test_vendored.py` fails if it was edited.

## Running the web app against a local API

There is no local Postgres on the runner, so the API runs on LXC 800 (the smoke stack, or a compose project of your own). In development the
web app can take a pasted token (`VITE_DEV_TOKEN_LOGIN=1`), never in a production build.
