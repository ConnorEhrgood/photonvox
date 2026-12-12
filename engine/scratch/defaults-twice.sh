#!/usr/bin/env bash
# What `upgrade.php --defaults` does to the domains already on an engine: run twice on a scratch engine holding a copy of a live domain
# (engine/staging/load_copy.py), each run diffed (engine/scratch/snapshot.py). Item 2 of docs/ENGINE.md "What --defaults does".
#   [AS=root] engine/scratch/defaults-twice.sh <engine name> <out dir> <the copied domain's uuid>
set -euo pipefail
cd "$(dirname "$0")/../.."
NAME=${1:?engine name}; OUT=${2:?out dir}; FOCUS=${3:?domain uuid}; AS=${AS:-www-data}
S=engine/scratch/scratch.sh
mkdir -p -m 700 "$OUT"
snap() { $S x "$NAME" python3 - save "$1" < engine/scratch/snapshot.py; }
diffs() { $S x "$NAME" python3 - diff "$1" "$2" "$FOCUS" < engine/scratch/snapshot.py > "$OUT/$3.json"; python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print(' ', sys.argv[2], json.dumps(d['summary']), json.dumps(d['summary_files']))" "$OUT/$3.json" "$3"; }
defaults() {
  local t0; t0=$(date +%s.%N)
  $S defaults "$NAME" "$([ "$AS" = root ] && echo root)" > "$OUT/$1.log" 2>&1
  echo "  --defaults ($1, as $AS): exit $?, $(python3 -c "import time,sys; print(round(time.time() - float(sys.argv[1]), 1))" "$t0") s"
}
snap before
defaults run-1; snap after-1; diffs before after-1 "first-run"
defaults run-2; snap after-2; diffs after-1 after-2 "second-run"
