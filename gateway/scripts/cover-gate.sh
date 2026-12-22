#!/usr/bin/env bash
# The gateway's coverage gate (docs/A1-PLAN.md §10.1, P5): 100.0% of statements in each package and file listed in TARGETS.
#   scripts/cover-gate.sh cover.out      read a profile from `go test -coverprofile` (make test-gateway writes gateway/cover.out)
#   scripts/cover-gate.sh                run the targets' own tests first (GO names the go binary; default ~/.local/go1.27.5/bin/go)
#   scripts/cover-gate.sh --self-test    check this script against made-up profiles
# Go measures statements, not branches: the gated packages stay small and each branch is a table row (§10.10). A package target counts only
# its own files (not its subpackages); a file target counts that file alone. A block that shows up more than once (one test binary per
# package) counts as covered when any copy ran.
set -euo pipefail
cd "$(dirname "$0")/.."

# P11 added presence's state derivation and fan-out (internal/presence/engine.go, the hub's wrapper, is exercised by the call scenarios in
# internal/calls, which a per-package profile does not count, so it is not a target).
# A3 (push): the push interface and the FCM sender (account, JWT, access token, retries) are pure logic over a fake server, so each is held to 100.0%.
TARGETS=(internal/devauth internal/registry internal/limits internal/session/revoke.go internal/presence/derive.go internal/presence/presence.go
         internal/push internal/push/fcm internal/sdp)
# The December audit (VOX-B-7) added the check of a device's SDP, which stands between the internet and FreeSWITCH's parser.
# P0 shipped this gate before the code, allowing a target to be missing while internal/ held only P0's and P1's packages. P5 built every
# target, so none may be missing now (ALLOW_MISSING=0): code moved or built under another name (internal/limit, or
# internal/session/revocation.go) fails the gate instead of being skipped.
ALLOW_MISSING=0

# gate <profile> <module root> <allow missing: 0|1> <target>...: prints one line per target and returns 1 if any fails. Allowing a missing
# target is kept for the self-test only.
gate() {
  local profile=$1 root=$2 allow=$3; shift 3
  local module; module=$(awk '$1 == "module" { print $2; exit }' "$root/go.mod")
  [ -n "$module" ] || { echo "FAIL  no module line in $root/go.mod"; return 1; }
  [ -f "$profile" ] || { echo "FAIL  no coverage profile at $profile"; return 1; }
  local fail=0 t total covered pct
  while read -r t total covered; do
    if [ ! -e "$root/$t" ]; then
      if [ "$allow" = 1 ]; then echo "skip  $t (not built yet)"; continue; fi
      echo "FAIL  $t is missing"; fail=1; continue
    fi
    if [ "$total" = 0 ]; then echo "FAIL  $t has no statements in the profile (no tests ran for it?)"; fail=1; continue; fi
    pct=$(awk -v c="$covered" -v n="$total" 'BEGIN { printf "%.1f", 100 * c / n }')
    if [ "$covered" = "$total" ]; then
      echo "ok    $t 100.0% of $total statements"
    else
      echo "FAIL  $t $pct% ($covered of $total statements); needs 100.0%"; fail=1
    fi
  done < <(awk -v mod="$module/" -v targets="$*" '
    BEGIN { n = split(targets, T, " ") }
    /^mode:/ { next }
    NF == 3 {
      if (!($1 in S)) { S[$1] = $2; C[$1] = 0 }
      if ($3 > 0) C[$1] = 1
    }
    END {
      for (k in S) {
        file = k; sub(/:[0-9]+\.[0-9]+,[0-9]+\.[0-9]+$/, "", file)
        if (index(file, mod) != 1) continue
        rel = substr(file, length(mod) + 1)
        dir = rel; if (!sub(/\/[^\/]*$/, "", dir)) dir = "."
        for (i = 1; i <= n; i++) {
          t = T[i]
          if ((t ~ /\.go$/ && rel == t) || (t !~ /\.go$/ && dir == t)) { total[t] += S[k]; if (C[k]) cov[t] += S[k] }
        }
      }
      for (i = 1; i <= n; i++) printf "%s %d %d\n", T[i], total[T[i]], cov[T[i]]
    }' "$profile")
  return $fail
}

self_test() {
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
  local m=example.test/m bad=0 cases=0
  mkdir -p "$tmp/internal/a/sub" "$tmp/internal/b" "$tmp/internal/empty"
  echo "module $m" > "$tmp/go.mod"
  touch "$tmp/internal/a/a.go" "$tmp/internal/b/one.go" "$tmp/internal/b/two.go"
  prof() { local f="$tmp/$1.out"; shift; { echo "mode: atomic"; printf '%s\n' "$@"; } > "$f"; echo "$f"; }
  expect() {   # expect <want exit> <name> <profile> <allow> <target>...
    local want=$1 name=$2; shift 2
    local got=0; gate "$@" > "$tmp/log" || got=$?
    cases=$((cases + 1))
    if [ "$got" != "$want" ]; then echo "FAIL  $name (exit $got, want $want)"; sed 's/^/        /' "$tmp/log"; bad=1; fi
  }
  local full partial dup sub file
  full=$(prof full "$m/internal/a/a.go:3.2,5.3 2 1" "$m/internal/a/a.go:7.2,7.9 1 4")
  partial=$(prof partial "$m/internal/a/a.go:3.2,5.3 2 1" "$m/internal/a/a.go:7.2,7.9 1 0")
  dup=$(prof dup "$m/internal/a/a.go:3.2,5.3 2 0" "$m/internal/a/a.go:3.2,5.3 2 3")
  sub=$(prof sub "$m/internal/a/a.go:3.2,5.3 2 1" "$m/internal/a/sub/s.go:1.1,2.2 5 0" "other.test/x/internal/a/z.go:1.1,2.2 1 0")
  file=$(prof file "$m/internal/b/one.go:1.1,2.2 3 1" "$m/internal/b/two.go:1.1,2.2 3 0")
  expect 0 "every statement covered passes"                 "$full" "$tmp" 0 internal/a
  expect 1 "one uncovered block fails"                      "$partial" "$tmp" 0 internal/a
  expect 0 "a block covered by any copy counts as covered"  "$dup" "$tmp" 0 internal/a
  expect 0 "subpackages and other modules are not counted"  "$sub" "$tmp" 0 internal/a
  expect 0 "a file target counts that file only"            "$file" "$tmp" 0 internal/b/one.go
  expect 1 "an uncovered file target fails"                 "$file" "$tmp" 0 internal/b/two.go
  expect 0 "a missing target is skipped while allowed"      "$full" "$tmp" 1 internal/a internal/notyet
  expect 1 "a missing target fails once not allowed"        "$full" "$tmp" 0 internal/a internal/notyet
  expect 1 "a target with no statements fails"              "$full" "$tmp" 0 internal/empty
  expect 1 "a missing profile fails"                        "$tmp/none.out" "$tmp" 0 internal/a
  [ $bad = 0 ] && echo "cover-gate self-test: $cases cases ok"
  return $bad
}

case "${1:-}" in
  --self-test) self_test; exit ;;
  "")
    GO=${GO:-$HOME/.local/go1.27.5/bin/go}
    pkgs=()
    for t in "${TARGETS[@]}"; do
      d=$t; [[ $t == *.go ]] && d=$(dirname "$t")
      [ -d "$d" ] && pkgs+=("./$d")
    done
    PROFILE=$(mktemp); trap 'rm -f "$PROFILE"' EXIT
    echo "mode: atomic" > "$PROFILE"
    if [ ${#pkgs[@]} -gt 0 ]; then GOTOOLCHAIN=local "$GO" test -race -count=1 -coverprofile="$PROFILE" "${pkgs[@]}" > /dev/null; fi
    ;;
  -*) echo "usage: scripts/cover-gate.sh [profile | --self-test]" >&2; exit 2 ;;
  *) PROFILE=$1 ;;
esac
gate "$PROFILE" . "$ALLOW_MISSING" "${TARGETS[@]}"
