.PHONY: test test-unit test-web test-api test-gateway test-calling smoke screenshots
# The gateway builds with the suite's pinned Go (docs/A1-PLAN.md D18), never a newer one fetched on the fly (GOTOOLCHAIN=local).
GO ?= $(HOME)/.local/go1.27.5/bin/go
GO_VERSION := go1.27.5

test: ; scripts/test-all.sh
test-unit: ; cd api && $(HOME)/.venvs/photonvox/bin/python -m pytest tests/unit -q
test-web: ; cd web && npx tsc --noEmit -p tsconfig.app.json && npx vitest run
test-api: ; COVERAGE=1 scripts/remote-test.sh
smoke: ; scripts/smoke-stack.sh
screenshots: ; cd web && node scripts/screenshots.mjs

# vox-gateway: vet, tests under the race detector with coverage, then the 100% gate (gateway/scripts/cover-gate.sh, after its self-test).
test-gateway: export GOTOOLCHAIN := local
test-gateway:
	@$(GO) version 2>/dev/null | grep -q ' $(GO_VERSION) ' \
	  || { echo "make test-gateway needs Go $(GO_VERSION) at $(GO); found: $$($(GO) version 2>&1)" >&2; exit 1; }
	cd gateway && $(GO) vet ./... && $(GO) test -race -count=1 -cover -coverprofile=cover.out ./... \
	  && scripts/cover-gate.sh --self-test && scripts/cover-gate.sh cover.out

# @photonvox/calling: vox-gateway-testbed first, once P6's source exists (test/web/e2e.gateway.test.ts runs against it, and is skipped
# while it is not built), both type checks (core without the DOM, web with it), a check that every .ts file under src/ and test/ is in one
# of them, then the tests with the coverage thresholds.
test-calling: export GOTOOLCHAIN := local
test-calling:
	@if [ -d gateway/cmd/vox-gateway-testbed ]; then cd gateway && $(GO) build -o ../packages/calling/.testbed/vox-gateway-testbed ./cmd/vox-gateway-testbed; fi
	cd packages/calling && { test -d node_modules || npm ci --no-audit --no-fund; } \
	  && npx tsc --noEmit -p tsconfig.core.json && npx tsc --noEmit -p tsconfig.web.json && scripts/check-typed.sh && npx vitest run --coverage
