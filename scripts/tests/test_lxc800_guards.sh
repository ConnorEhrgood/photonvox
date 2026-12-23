#!/usr/bin/env bash
# The guards of the scripts that run on LXC 800 (remote-test.sh, smoke-stack.sh):  scripts/tests/test_lxc800_guards.sh
# They must refuse production hosts, a folder outside /root/vox-test/ (or scripts/sipp.sh's) and a project name outside
# ^photonvox-test(-[a-z0-9]+)?$ before anything leaves the runner, and pass the rest. The folder must follow the project when it is not set,
# remote-test.sh must take an exit code only from its own run, and smoke-stack.sh must pass only on its last line.
# No host is reached: ssh and scp here are fakes that record their arguments. By default they fail; with FAKE_MODE=ok they succeed, scp
# keeps the uploaded scripts in $TMP/up, and ssh answers `cat .../run.done` with $FAKE_DONE (@ID@ becomes the uploaded run's id) and the
# smoke script with $FAKE_SMOKE_OUT.
set -euo pipefail
cd "$(dirname "$0")/../.."
# test-all.sh passes the caller's VOX_TEST_DIR and VOX_TEST_PROJECT through; each case here sets its own.
unset VOX_TEST_DIR VOX_TEST_PROJECT VOX_TEST_POLL VOX_TEST_WAIT VOX_TEST_SSH COVERAGE VOX_STAGING_E2E FAKE_MODE FAKE_DONE FAKE_NEVER FAKE_SMOKE_OUT
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
mkdir "$TMP/bin" "$TMP/up"
cat > "$TMP/bin/ssh" <<FAKE
#!/bin/bash
echo "ssh \$*" >> "$TMP/calls"
[ "\${FAKE_MODE:-}" = ok ] || exit 255
case "\$*" in
  *"test -f "*/run.done*) [ -z "\${FAKE_NEVER:-}" ] || exit 1 ;;
  *"cat "*/run.done*) id=\$(sed -n 's/^# run: //p' "$TMP/up/run.sh"); printf '%s' "\${FAKE_DONE:-}" | sed "s/@ID@/\$id/" ;;
  *"cat "*/run.out*) echo "fake run.out" ;;
  *-smoke.sh*) printf '%s' "\${FAKE_SMOKE_OUT:-}" ;;
esac
exit 0
FAKE
cat > "$TMP/bin/scp" <<FAKE
#!/bin/bash
echo "scp \$*" >> "$TMP/calls"
[ "\${FAKE_MODE:-}" = ok ] || exit 255
for a in "\$@"; do case "\$a" in *.sh) [ -f "\$a" ] && cp "\$a" "$TMP/up/";; esac; done
exit 0
FAKE
chmod +x "$TMP/bin/ssh" "$TMP/bin/scp"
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
  for d in /root/vox-test /root/vox-test/ /root/vox-test/../etc /root/vox-test/a/../../etc "/root/vox-test/a b" '/root/vox-test/a;rm' /root/vox-testx /tmp/x \
           /root/vox-test/sipp /root/vox-test/sipp/logs; do
    refused "$s" "VOX_TEST_DIR" VOX_TEST_DIR="$d"
  done
  refused "$s" "VOX_TEST_DIR /root/vox-test/sipp" VOX_TEST_PROJECT=photonvox-test-sipp     # the folder it would derive is sipp.sh's
  for p in photonvox photonvox-smoke photonvox-test- photonvox-test-P0 photonvox-test-p0-x 'photonvox-test-p0;rm' photonvox-test_p0 " photonvox-test"; do
    refused "$s" "VOX_TEST_PROJECT" VOX_TEST_PROJECT="$p"
  done
  passes "$s"
  passes "$s" VOX_TEST_DIR=/root/vox-test/p0 VOX_TEST_PROJECT=photonvox-test-p0
  passes "$s" VOX_TEST_DIR=/root/vox-test/p10/run.2 VOX_TEST_PROJECT=photonvox-test
done

# drive <script> <env>...: runs the script against the succeeding fakes; $out holds its output, $code its exit status.
drive() {
  local s=$1; shift; n=$((n + 1)); rm -f "$TMP/calls" "$TMP"/up/*
  code=0; out=$(env PATH="$TMP/bin:$PATH" VOX_TEST_SSH=fake-lxc800 VOX_TEST_POLL=0 FAKE_MODE=ok "$@" "scripts/$s" 2>&1) || code=$?
}
expect() {   # expect <case> <condition...>
  local name=$1; shift
  "$@" || { echo "FAIL: $name; exit $code; output: $(printf '%s' "$out" | tail -3); calls: $(grep -o 'rm -rf [^ ]*' "$TMP/calls" 2>/dev/null | head -1)"; fail=1; }
}

# The folder follows the project when VOX_TEST_DIR is not set, so two projects never share one (and never sipp.sh's).
drive remote-test.sh FAKE_DONE="0 @ID@" VOX_TEST_PROJECT=photonvox-test-p2
expect "remote-test.sh: photonvox-test-p2 runs in /root/vox-test/p2" grep -q 'rm -rf /root/vox-test/p2 ' "$TMP/calls"
expect "remote-test.sh: photonvox-test-p2 passes with its own run.done" [ "$code" = 0 ]
expect "remote-test.sh: run.sh works in /root/vox-test/p2" grep -qx 'cd /root/vox-test/p2' "$TMP/up/run.sh"
drive remote-test.sh FAKE_DONE="0 @ID@"
expect "remote-test.sh: the default project runs in /root/vox-test/suite" grep -q 'rm -rf /root/vox-test/suite ' "$TMP/calls"
drive remote-test.sh FAKE_DONE="0 @ID@" VOX_TEST_PROJECT=photonvox-test-p2 VOX_TEST_DIR=/root/vox-test/p2/run.2
expect "remote-test.sh: VOX_TEST_DIR still wins when set" grep -q 'rm -rf /root/vox-test/p2/run.2 ' "$TMP/calls"
# An exit code counts only from this run's own run.done.
drive remote-test.sh FAKE_DONE="3 @ID@" VOX_TEST_PROJECT=photonvox-test-p2
expect "remote-test.sh: its own run's code passes through" [ "$code" = 3 ]
drive remote-test.sh FAKE_DONE="0 photonvox-test-p9-1765000000-42" VOX_TEST_PROJECT=photonvox-test-p2
expect "remote-test.sh: another run's run.done is a failure, not a pass" [ "$code" = 1 ]
expect "remote-test.sh: says the result is not its own" grep -q 'not this run' <<<"$out"
drive remote-test.sh FAKE_DONE="" VOX_TEST_PROJECT=photonvox-test-p2
expect "remote-test.sh: an empty run.done is a failure" [ "$code" = 1 ]
drive remote-test.sh FAKE_DONE="0" VOX_TEST_PROJECT=photonvox-test-p2
expect "remote-test.sh: a run.done without an id (the old form) is a failure" [ "$code" = 1 ]

# A run that is still going is waited for as long as VOX_TEST_WAIT says, then it is a failure, never a pass.
drive remote-test.sh FAKE_NEVER=1 VOX_TEST_WAIT=1 VOX_TEST_PROJECT=photonvox-test-p2
expect "remote-test.sh: a run that does not end in time is a failure" [ "$code" = 1 ]
expect "remote-test.sh: says how long it waited and where the run is" grep -q 'after 1 s: .*/root/vox-test/p2/run.out' <<<"$out"
drive remote-test.sh VOX_TEST_WAIT=long
expect "remote-test.sh: a wait that is not a number is refused" grep -q 'refused: VOX_TEST_WAIT' <<<"$out"

drive smoke-stack.sh FAKE_SMOKE_OUT="smoke: every check passed" VOX_TEST_PROJECT=photonvox-test-p2
expect "smoke-stack.sh: photonvox-test-p2 works in /root/vox-test/p2" grep -q 'rm -rf /root/vox-test/p2 ' "$TMP/up/smoke.sh"
expect "smoke-stack.sh: passes on its last line" [ "$code" = 0 ]
# The browser softphone's checks (docs/A1-PLAN.md P10): the image is built with a gateway origin, and the run fails without microphone=(self),
# that origin in connect-src, the calling code, or with the fake engine in the bundle.
expect "smoke-stack.sh: builds the web image with a gateway origin" grep -q 'echo "VITE_GATEWAY_ORIGINS=wss://gateway.smoke.test:8443"' "$TMP/up/smoke.sh"
expect "smoke-stack.sh: checks microphone=(self)" grep -qF "grep -c 'microphone=(self)'" "$TMP/up/smoke.sh"
expect "smoke-stack.sh: checks the gateway in connect-src" grep -qF 'grep -c "connect-src [^;]*wss://gateway.smoke.test:8443"' "$TMP/up/smoke.sh"
expect "smoke-stack.sh: greps the bundle for the fake engine's mark" grep -qF "grep -rlF 'photonvox-fake-calling' /usr/share/nginx/html" "$TMP/up/smoke.sh"
expect "smoke-stack.sh: fails on any of them" grep -qF '[ "$web_fake" = 0 ]' "$TMP/up/smoke.sh"
drive smoke-stack.sh FAKE_SMOKE_OUT="smoke: every check passed"
expect "smoke-stack.sh: the default project works in /root/vox-test/smoke" grep -q 'rm -rf /root/vox-test/smoke ' "$TMP/up/smoke.sh"
# ssh says 0 but the run printed nothing, or stopped before its last line: that is how the first smoke run passed falsely.
drive smoke-stack.sh FAKE_SMOKE_OUT=""
expect "smoke-stack.sh: an empty run with status 0 fails" [ "$code" = 1 ]
expect "smoke-stack.sh: says the last line is missing" grep -q 'without its last line' <<<"$out"
drive smoke-stack.sh FAKE_SMOKE_OUT="healthz: ok"
expect "smoke-stack.sh: a run cut short fails" [ "$code" = 1 ]

# Smoke ports are derived from the project's name: the defaults and every A1 package's project (docs/A1-PLAN.md §5) get ports of their own.
port() { local N=$(( $(printf '%s' "$1" | cksum | cut -d' ' -f1) % 500 )); echo $((18200 + 2 * N)); }
n=$((n + 1))
dups=$(for p in photonvox-test photonvox-test-smoke photonvox-test-p{0..13} photonvox-test-l{0..3}; do port "$p"; done | sort | uniq -d)
[ -z "$dups" ] || { echo "FAIL: A1 projects share smoke ports: $dups"; fail=1; }
grep -q 'cksum | cut -d'"' '"' -f1) % 500 ))' scripts/smoke-stack.sh || { echo "FAIL: smoke-stack.sh no longer derives its ports as this test does"; fail=1; }

[ $fail = 0 ] && echo "LXC 800 guards: $n cases ok"
exit $fail
