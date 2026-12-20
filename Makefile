.PHONY: test test-unit test-web test-api test-gateway test-calling test-mobile smoke screenshots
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

# apps/mobile (docs/A3-ANDROID.md): the Android app. Types (strict) and Jest always (Node 22.13+; ~/opt/node24 is used when the default is older);
# then the Gradle build and the JVM tests when the toolchain is there (ANDROID_HOME and a JDK 21: $JAVA_HOME or ~/opt/jdk21), else skipped
# with a message. Gradle goes --offline first (works with no network once a build has been done) and online only if that fails.
MOBILE_NODE ?= $(firstword $(wildcard $(HOME)/opt/node24/bin))
test-mobile:
	@set -e; export PATH="$(if $(MOBILE_NODE),$(MOBILE_NODE):)$$PATH"; \
	  cd apps/mobile; test -d node_modules || npm ci --no-audit --no-fund; \
	  npx tsc --noEmit; npx jest --ci; \
	  JDK="$${JAVA_HOME:-$(HOME)/opt/jdk21}"; SDK="$${ANDROID_HOME:-$(HOME)/opt/android-sdk}"; \
	  if [ -x "$$JDK/bin/java" ] && "$$JDK/bin/java" -version 2>&1 | grep -q 'version "21' && [ -d "$$SDK/platforms" ]; then \
	    cd android; export JAVA_HOME="$$JDK" ANDROID_HOME="$$SDK"; \
	    ./gradlew --offline -q assembleDebug testDebugUnitTest || ./gradlew -q assembleDebug testDebugUnitTest; \
	    echo "BUILD OK: app/build/outputs/apk/debug/app-debug.apk"; \
	  else echo "test-mobile: Gradle build and JVM tests SKIPPED (need JDK 21 at \$$JAVA_HOME or ~/opt/jdk21, and the Android SDK at \$$ANDROID_HOME or ~/opt/android-sdk)"; fi
