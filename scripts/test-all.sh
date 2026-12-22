#!/usr/bin/env bash
# Every suite, in order, stopping at the first failure:  scripts/test-all.sh [--no-api] [--smoke]
#   the API's pure-logic tests here, the agent's and the simulator's, A1's engine scripts (against a fake engine and a throwaway
#   PostgreSQL on this machine; with them vox-gateway's installer, seed-a1's runner side, the headless harness in Chromium and, where
#   SIPp is installed, phone-answer.xml), vox-gateway (Go 1.27.5 checked first; vet, race tests, the 100% gate),
#   @photonvox/calling (types, tests with coverage), the Android app (apps/mobile: types, Jest, and the Gradle build with its JVM tests
#   where JDK 21 and the Android SDK exist), the web (types, tests with the coverage ratchet), then the full API suite on LXC 800 with
#   coverage and the critical-module check (scripts/remote-test.sh). VOX_TEST_DIR and VOX_TEST_PROJECT pass through to the LXC 800 scripts.
#   --no-api   skip the API suite (it needs LXC 800)
#   --smoke    also boot the whole stack there and check it from outside (scripts/smoke-stack.sh, a few minutes)
set -euo pipefail
cd "$(dirname "$0")/.."
step() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
API=1; SMOKE=0
for a in "$@"; do case "$a" in --no-api) API=0;; --smoke) SMOKE=1;; *) echo "unknown option $a" >&2; exit 2;; esac; done
PY=${PHOTONVOX_VENV:-$HOME/.venvs/photonvox}/bin/python

step "inventory: parsers"; scripts/inventory/tests/test_parsers.sh
step "scripts: the LXC 800 guards (no host reached)"; scripts/tests/test_lxc800_guards.sh
step "scripts: deploy.sh against fakes (no host reached)"; scripts/tests/test_deploy.sh
step "api: pure-logic tests (no database)"; (cd api && "$PY" -m pytest tests/unit -p no:warnings -p no:cacheprovider -q 2>&1 | tail -3)
step "agent and simulator"; (cd agent && "$PY" -m pytest tests -p no:warnings -p no:cacheprovider -q 2>&1 | tail -1); "$PY" -m pytest sim/tests -p no:warnings -p no:cacheprovider -q 2>&1 | tail -1
step "engine: A1's scripts against a fake engine (bash -n, the renders, the SQL on a throwaway PostgreSQL, the gateway's installer, the harness)"; "$PY" -m pytest engine/tests -p no:warnings -p no:cacheprovider -q 2>&1 | tail -1
step "gateway: Go 1.27.5, vet, race tests, coverage gate"; make -s test-gateway
step "calling: the testbed if P6 built it, types (core, web), tests with coverage"; make -s test-calling 2>&1 | grep -E "Tests |Statements|Branches|error|ERROR|check-typed|not type-checked|^  (src|test)/|^e2e:"
step "mobile: the Android app (types, Jest, and the Gradle build with its JVM tests when JDK 21 and the Android SDK are here)"; make -s test-mobile 2>&1 | grep -E "Tests:|Test Suites:|BUILD|FAILED|rror|SKIPPED"
step "web: vendored shell, sign-in and styles (photon-ui beside this repo)"; node ../photon-ui/scripts/sync-vendored.mjs web/src --css --base --auth --check
step "web: types"; (cd web && npx tsc --noEmit -p tsconfig.app.json)
step "web: tests, with the coverage ratchet"; (cd web && npx vitest run --coverage 2>&1 | grep -E "Tests |All files|ERROR" )
if [ "$API" = 1 ]; then step "api: full suite on LXC 800, with coverage"; COVERAGE=1 ./scripts/remote-test.sh 2>&1 | tail -4; fi
if [ "$SMOKE" = 1 ]; then step "the whole stack: smoke test on LXC 800"; ./scripts/smoke-stack.sh 2>&1 | grep -v "^ Container\|^ Network\|^ Volume\|^#" | tail -12; fi
printf '\n\033[1mall green\033[0m\n'
