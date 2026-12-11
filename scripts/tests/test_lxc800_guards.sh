#!/usr/bin/env bash
# The guards of the scripts that run on LXC 800 (remote-test.sh, smoke-stack.sh):  scripts/tests/test_lxc800_guards.sh
# They must refuse production hosts, a folder outside /root/vox-test/ and a project name outside ^photonvox-test(-[a-z0-9]+)?$ before
# anything leaves the runner, and pass the rest. No host is reached: ssh and scp here are fakes that record their arguments and fail.
set -euo pipefail
cd "$(dirname "$0")/../.."
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
mkdir "$TMP/bin"
for tool in ssh scp; do printf '#!/bin/sh\necho "%s $*" >> "%s/calls"\nexit 255\n' "$tool" "$TMP" > "$TMP/bin/$tool"; chmod +x "$TMP/bin/$tool"; done
fail=0; n=0

# run <script> <env assignment>...: the script's first line of output; $TMP/calls holds what it tried to reach.
run() { local s=$1; shift; rm -f "$TMP/calls"; env PATH="$TMP/bin:$PATH" VOX_TEST_SSH=fake-lxc800 "$@" "scripts/$s" 2>&1 | head -1 || true; }
refused() {   # refused <script> <wanted message part> <env>...
  local s=$1 want=$2; shift 2; n=$((n + 1))
  local out; out=$(run "$s" "$@")
  if [[ $out != *"refused: $want"* ]] || [ -e "$TMP/calls" ]; then
    echo "FAIL: $s with $* should be refused ($want) before reaching a host; got: $out; calls: $(cat "$TMP/calls" 2>/dev/null)"; fail=1
  fi
}
passes() {   # passes <script> <env>...: gets past the guards (to the fake ssh, which answers nothing)
  local s=$1; shift; n=$((n + 1))
  local out; out=$(run "$s" "$@")
  if [[ $out == *"refused: VOX_TEST"* ]] || ! grep -q '^ssh fake-lxc800 ' "$TMP/calls" 2>/dev/null; then
    echo "FAIL: $s with $* should pass the guards; got: $out"; fail=1
  fi
}

for s in remote-test.sh smoke-stack.sh; do
  refused "$s" "prod is production" VOX_TEST_SSH=prod
  refused "$s" "deploy@144.202.2.169 is production" VOX_TEST_SSH=deploy@144.202.2.169
  for d in /root/vox-test /root/vox-test/ /root/vox-test/../etc /root/vox-test/a/../../etc "/root/vox-test/a b" '/root/vox-test/a;rm' /root/vox-testx /tmp/x; do
    refused "$s" "VOX_TEST_DIR" VOX_TEST_DIR="$d"
  done
  for p in photonvox photonvox-smoke photonvox-test- photonvox-test-P0 photonvox-test-p0-x 'photonvox-test-p0;rm' photonvox-test_p0 " photonvox-test"; do
    refused "$s" "VOX_TEST_PROJECT" VOX_TEST_PROJECT="$p"
  done
  passes "$s"
  passes "$s" VOX_TEST_DIR=/root/vox-test/p0 VOX_TEST_PROJECT=photonvox-test-p0
  passes "$s" VOX_TEST_DIR=/root/vox-test/p10/run.2 VOX_TEST_PROJECT=photonvox-test
done

# Smoke ports are derived from the project's name: the defaults and every A1 package's project (docs/A1-PLAN.md §5) get ports of their own.
port() { local N=$(( $(printf '%s' "$1" | cksum | cut -d' ' -f1) % 500 )); echo $((18200 + 2 * N)); }
n=$((n + 1))
dups=$(for p in photonvox-test photonvox-test-smoke photonvox-test-p{0..13} photonvox-test-l{0..3}; do port "$p"; done | sort | uniq -d)
[ -z "$dups" ] || { echo "FAIL: A1 projects share smoke ports: $dups"; fail=1; }
grep -q 'cksum | cut -d'"' '"' -f1) % 500 ))' scripts/smoke-stack.sh || { echo "FAIL: smoke-stack.sh no longer derives its ports as this test does"; fail=1; }

[ $fail = 0 ] && echo "LXC 800 guards: $n cases ok"
exit $fail
