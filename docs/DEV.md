# PhotonVox: development

## Where things run

| What | Where | How |
|---|---|---|
| API pure-logic tests | the runner | `~/.venvs/photonvox` (`python3 -m venv ~/.venvs/photonvox && ~/.venvs/photonvox/bin/pip install -r api/requirements-dev.txt`), then `cd api && ~/.venvs/photonvox/bin/python -m pytest tests/unit` |
| API full suite (needs Postgres) | LXC 800 | `scripts/remote-test.sh [pytest args]`; `COVERAGE=1` adds branch coverage and the critical-module check. Compose project `photonvox-test` in folder `/root/vox-test/suite` (both can be changed: below), taken down after each run |
<<<<<<< HEAD
| The whole stack | LXC 800 | `scripts/smoke-stack.sh`: builds `docker-compose.yml` (the web image from the repo root, as in production) and boots it as project `photonvox-test-smoke` in `/root/vox-test/smoke`, checks the API and that the web answers on 8080, that it sends `microphone=(self)` and the build's (made-up) gateway in `connect-src`, and that its bundle carries the calling code and none of the development-only fake engine, removes everything it made |
| vox-gateway (Go) | the runner | `make test-gateway`: Go **1.27.5** at `~/.local/go1.27.5` (checksum-verified from go.dev; raised from the suite's 1.27.4 on 2026-12-12 for two standard-library advisories, A1-PLAN D18; anything else is refused, and `GOTOOLCHAIN=local` stops Go fetching another), `go vet`, the tests under `-race` with coverage, then `gateway/scripts/cover-gate.sh` (100% of statements on `internal/devauth`, `internal/registry`, `internal/limits` and `internal/session/revoke.go`; since P5 every target must exist). `santhosh-tekuri/jsonschema/v6` is a test-only dependency (contract tests); never run `go mod tidy` before P6 imports sipgo, or it drops it. Fuzz one target at a time: `cd gateway && GOTOOLCHAIN=local ~/.local/go1.27.5/bin/go test -run '^$' -fuzz '^FuzzOpenRegistry$' -fuzztime 30s ./internal/registry` (the others: `FuzzDecode` in `internal/protocol`, `FuzzParseSPKI` and `FuzzVerifyConnect` in `internal/devauth`, `FuzzSignatureHeader` in `internal/admin`). `govulncheck` v1.10.0 is pinned at `~/.local/bin/govulncheck` (`cd gateway && PATH=~/.local/go1.27.5/bin:$PATH ~/.local/bin/govulncheck ./...`) |
| `@photonvox/calling` | the runner | `make test-calling`: `npm ci` in `packages/calling` if needed, `tsc` twice (`tsconfig.core.json`: no DOM, `src/core` and every test and fake under `test/`; `tsconfig.web.json`: with the DOM, `src/web` and `test/web/`), `scripts/check-typed.sh` (fails if a `.ts` file under `src/` or `test/` is in neither), `vitest run --coverage`. Tests and fakes go flat in `test/`; a test that needs the DOM goes in `test/web/`. Neither program has Node's types, so tests do not read files: `vitest.config.ts` reads `contract/calling/v1` and `contract/gateway/v1` and hands them over with `provide` (`test/contract.ts`) |
| Web | the runner | `cd web && npm ci`, `npx vitest run`, `npx tsc --noEmit -p tsconfig.app.json`, `npm run dev` (port **5183**). The web app reads `@photonvox/calling` from `packages/calling/src` through aliases (`vite.config.ts`, `vitest.config.ts`, `tsconfig.app.json` `paths`; the browser softphone in `src/calling/` imports both entry points); its image builds from the repo root (`web/Dockerfile`, root `.dockerignore`). The dev server listens on the LAN and may serve only `web/` and `packages/calling/src` (`server.fs.allow`) |
| Screenshots | the runner | `cd web && node scripts/screenshots.mjs [name]`: every page at 1440×900, 820×1180 and 390×844 into `web/screenshots/` (git-ignored), then look at them. The softphone's rows (`calls-*`, `my-phone*`, `users-apps`, `pairing-code`, `users-ring`) run with `VITE_FAKE_CALLING`: the real calling engine against the scripted gateway of `src/calling/fakeEngine.ts`, set up per row (its scenario in sessionStorage `pv-fake-calling`) |
=======
| The whole stack | LXC 800 | `scripts/smoke-stack.sh`: builds `docker-compose.yml` (the web image from the repo root, as in production) and boots it as project `photonvox-test-smoke` in `/root/vox-test/smoke`, checks the API and that the web answers on 8080, removes everything it made |
| vox-gateway (Go) | the runner | `make test-gateway`: Go **1.27.5** at `~/.local/go1.27.5` (checksum-verified from go.dev; raised from the suite's 1.27.4 on 2026-12-12 for two standard-library advisories, A1-PLAN D18; anything else is refused, and `GOTOOLCHAIN=local` stops Go fetching another), `go vet`, the tests under `-race` with coverage, then `gateway/scripts/cover-gate.sh` (100% of statements on `internal/devauth`, `internal/registry`, `internal/limits` and `internal/session/revoke.go`; since P5 every target must exist). `santhosh-tekuri/jsonschema/v6` is a test-only dependency (contract tests). The call scenarios (`internal/calls/scenarios_test.go`) run the real gateway against `internal/fakefs`, a fake FreeSWITCH, and end with the canary sweep. `gateway/scripts/build.sh [out]` builds the binary reproducibly (static, `-trimpath`, no VCS stamp; it prints the SHA-256). Fuzz one target at a time: `cd gateway && GOTOOLCHAIN=local ~/.local/go1.27.5/bin/go test -run '^$' -fuzz '^FuzzOpenRegistry$' -fuzztime 30s ./internal/registry` (the others: `FuzzDecode` in `internal/protocol`, `FuzzParseSPKI` and `FuzzVerifyConnect` in `internal/devauth`, `FuzzSignatureHeader` in `internal/admin`). `govulncheck` v1.10.0 is pinned at `~/.local/bin/govulncheck` (`cd gateway && PATH=~/.local/go1.27.5/bin:$PATH ~/.local/bin/govulncheck ./...`) |
| `@photonvox/calling` | the runner | `make test-calling`: `npm ci` in `packages/calling` if needed, `tsc` twice (`tsconfig.core.json`: no DOM, `src/core` and every test and fake under `test/`; `tsconfig.web.json`: with the DOM, `src/web` and `test/web/`), `scripts/check-typed.sh` (fails if a `.ts` file under `src/` or `test/` is in neither), `vitest run --coverage`. Tests and fakes go flat in `test/`; a test that needs the DOM goes in `test/web/`. Neither program has Node's types, so tests do not read files: `vitest.config.ts` reads `contract/calling/v1` and `contract/gateway/v1` and hands them over with `provide` (`test/contract.ts`). It first builds `gateway/cmd/vox-gateway-testbed` (P6: the gateway and a fake FreeSWITCH on 127.0.0.1) into `packages/calling/.testbed/`, which `test/web/e2e.gateway.test.ts` runs against |
| Web | the runner | `cd web && npm ci`, `npx vitest run`, `npx tsc --noEmit -p tsconfig.app.json`, `npm run dev` (port **5183**). The web app reads `@photonvox/calling` from `packages/calling/src` through aliases (`vite.config.ts`, `vitest.config.ts`, `tsconfig.app.json` `paths`; `src/calling/package.ts` puts the `paths` through tsc until P10's code imports the package); its image builds from the repo root (`web/Dockerfile`, root `.dockerignore`). The dev server listens on the LAN and may serve only `web/` and `packages/calling/src` (`server.fs.allow`) |
| Screenshots | the runner | `cd web && node scripts/screenshots.mjs [name]`: every page at 1440×900, 820×1180 and 390×844 into `web/screenshots/` (git-ignored), then look at them |
>>>>>>> a1/p6
| Contracts (`contract/calling/v1`, `contract/gateway/v1`) | the runner | Checked from all three languages: `api/tests/unit/test_{calling,gateway}_contract.py` (in `make test-unit`), `gateway/internal/protocol` (in `make test-gateway`), `packages/calling/test/contract.test.ts`, `test/gateway-contract.test.ts` and `test/web/vectors.test.ts` (in `make test-calling`). After changing a vector or the registry sample, run `~/.venvs/photonvox/bin/python contract/make_vectors.py`; the Python suite fails while the committed files differ from what it writes. `contract/gateway/v1/semantic/` is hand-kept: a change to `samples/registry.1.json` that breaks a case shows in `test_gateway_contract.py` |
| A1's engine scripts | the runner | `~/.venvs/photonvox/bin/python -m pytest engine/tests -q` (about 2.5 minutes): `bash -n` on every engine script and `scripts/staging-check.sh`, the `apps` profile's render (`engine/apps_profile.py`, staging and production), and each script run against a fake engine (`engine/tests/conftest.py`, `fake_engine.py`: ssh runs the commands here, never on a host). The SQL runs on a PostgreSQL 15 the tests start themselves from `/usr/lib/postgresql/*/bin` (a temporary folder, socket only); without those binaries the SQL tests skip |
| Everything | | `scripts/test-all.sh [--no-api] [--smoke]` |

Dev ports: web **5183**, API **8113** (taken by nobody else: 5175, 5180–5182 and 8110–8112 are other agents').

## LXC 800 is shared

Its disk is small and d2 and d3 use it too. Never `docker system prune` or prune images globally. The test image `<project>-tests` (about
630 MB, mostly layers every project shares) is kept between runs to make them quick. When you stop for a while, remove your own image and
folder: `docker image rm <project>-tests` (e.g. `photonvox-test-p4-tests`) and `rm -rf /root/vox-test/<your folder>`. Never remove all of
`/root/vox-test`: other runs' folders and `scripts/sipp.sh`'s `/root/vox-test/sipp` live there. Clear the whole tree only when no run is
active (at the end of A1). The smoke script removes its own images and folder every time.

**Runs side by side.** `scripts/remote-test.sh` and `scripts/smoke-stack.sh` take two settings, so several agents can use LXC 800 at once:

| Setting | Rule | Default |
|---|---|---|
| `VOX_TEST_PROJECT` | Matches `^photonvox-test(-[a-z0-9]+)?$`. It names the Compose project, the containers, network and volumes, the uploads in `/tmp`, the systemd unit, the test image (`<project>-tests`) and, for the smoke, the image tag (`IMAGE_TAG`) and the ports. | `photonvox-test` (tests), `photonvox-test-smoke` (smoke) |
| `VOX_TEST_DIR` | A folder under `/root/vox-test/` (letters, digits, `.`, `_`, `-`; no `..`), never `/root/vox-test/sipp` (`scripts/sipp.sh`'s). It is replaced at the start of a run. | follows the project: `/root/vox-test/<name>` for `photonvox-test-<name>`, `/root/vox-test/suite` for `photonvox-test` (so `/root/vox-test/smoke` for the smoke) |

Anything else is refused before the runner reaches LXC 800 (`scripts/tests/test_lxc800_guards.sh`). Give each concurrent run its own
project; its folder follows, e.g. for A1's package P4: `VOX_TEST_PROJECT=photonvox-test-p4 scripts/remote-test.sh` runs in `/root/vox-test/p4`
(setting `VOX_TEST_DIR=/root/vox-test/p4` as well is the same). A test run and a smoke run must not use the same project at the same time.
Each test run carries an id in its `run.done`: if another run took the folder meanwhile, the run fails rather than report the other's
result. The smoke passes only when it ends with `smoke: every check passed`. The smoke's ports come from the project's name (API
18200–19198, web the next port) and are checked free before it starts.

## The shell and the directory client are vendored

- `web/src/shell/` comes from photon-ui: `node ~/projects/photon-ui/scripts/sync-vendored.mjs web/src` (never edit it here).
- `api/photonid_directory_client/` comes from `photonid/directory/client` (see its `VENDORED.md`); `tests/unit/test_vendored.py` fails if it was edited.

## Running the web app against a local API

There is no local Postgres on the runner, so the API runs on LXC 800 (the smoke stack, or a compose project of your own). In development the
web app can take a pasted token (`VITE_DEV_TOKEN_LOGIN=1`), never in a production build.

## The browser softphone in development

- **Which gateways:** `VITE_GATEWAY_ORIGINS` (`wss://host[:port]`, spaces or commas). The app shows calling only for a line whose gateway
  is in the list ("Calling isn't available in this build" otherwise), and the image writes the same list into its CSP `connect-src`
  (`web/Dockerfile` refuses anything but `wss://host[:port]`). Empty, the default: no calling.
- **Without a gateway:** `VITE_FAKE_CALLING=1 VITE_GATEWAY_ORIGINS=wss://gateway.fake.test:8443 npm run dev` runs the pages against the
  scripted gateway (`src/calling/fakeEngine.ts`). Set a scenario in the page's sessionStorage, `pv-fake-calling`, as
  `scripts/screenshots.mjs` does: `{"enrolled": [["<tenant id>", "<user key>", "<device id>"]], "ring": {"number": "+17245550199", "name":
  "Dana"}, "microphone": "denied"}`. A production build leaves the fake out entirely (`scripts/smoke-stack.sh` greps the image for it).
- **A real gateway:** `getUserMedia` needs a secure context, so open the dev server as `http://localhost:5183` (through a tunnel from
  another machine), and accept the staging certificate once by opening `https://10.10.0.60:8443/healthz`. The gateway URL itself always
  comes from vox-api (`GET /tenants/{tid}/me/lines`).
