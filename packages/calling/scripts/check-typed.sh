#!/usr/bin/env bash
# Every .ts file under src/ and test/ must be in one of the package's two type checks (tsconfig.core.json, tsconfig.web.json). vitest runs
# a test file wherever it sits, but only these two programs type-check it, so a file outside both would run with its types never checked.
#   scripts/check-typed.sh      (make test-calling runs it after both tsc runs)
set -euo pipefail
cd "$(dirname "$0")/.."
root=$(pwd -P)
listed=$( { npx tsc -p tsconfig.core.json --listFilesOnly; npx tsc -p tsconfig.web.json --listFilesOnly; } | sed "s#^$root/##" | sort -u)
missing=$(find src test -name '*.ts' | sort | comm -23 - <(printf '%s\n' "$listed"))
if [ -n "$missing" ]; then
  echo "not type-checked by tsconfig.core.json or tsconfig.web.json (move it under src/core, src/web, test/ or test/web/):" >&2
  printf '  %s\n' $missing >&2
  exit 1
fi
echo "check-typed: $(find src test -name '*.ts' | wc -l) files, each in a type check"
