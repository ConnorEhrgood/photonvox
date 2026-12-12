#!/usr/bin/env bash
# What FusionPBX's `upgrade.php --defaults` does on a scratch engine (docs/ENGINE.md "What --defaults does"): once on the fresh install, then
# for a brand-new domain, then once more. Runs from the runner against a scratch engine that is up (engine/scratch/scratch.sh up <name> ...);
# writes each diff (engine/scratch/snapshot.py) as JSON into <out dir>, outside git.
#   [AS=root] engine/scratch/record-defaults.sh <engine name> <out dir> [<new domain name> <new domain uuid>]   (default: as www-data, as vox-agent runs it)
set -euo pipefail
cd "$(dirname "$0")/../.."
NAME=${1:?engine name}; OUT=${2:?out dir}; DOM=${3:-new.vox.test}; UUID=${4:-d0000000-0000-4000-8000-00000000000a}; AS=${AS:-www-data}
S=engine/scratch/scratch.sh
mkdir -p -m 700 "$OUT"
snap() { $S x "$NAME" python3 - save "$1" < engine/scratch/snapshot.py; }
diffs() { $S x "$NAME" python3 - diff "$1" "$2" "$UUID" < engine/scratch/snapshot.py > "$OUT/$3.json"; python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print(' ', sys.argv[2], json.dumps(d['summary']), json.dumps(d['summary_files']))" "$OUT/$3.json" "$3"; }
defaults() {
  local t0; t0=$(date +%s.%N)
  $S defaults "$NAME" "$([ "$AS" = root ] && echo root)" > "$OUT/$1.log" 2>&1
  echo "  --defaults ($1, as $AS): exit $?, $(python3 -c "import time,sys; print(round(time.time() - float(sys.argv[1]), 1))" "$t0") s"
}
snap s0
defaults run-1-fresh; snap s1; diffs s0 s1 "1-fresh-install-again"
$S sql "$NAME" "insert into v_domains (domain_uuid, domain_name, domain_enabled, domain_description, insert_date) values ('$UUID', '$DOM', true, 'PhotonVox', now())"
snap s2
defaults run-2-new-domain; snap s3; diffs s2 s3 "2-new-domain"
defaults run-3-again; snap s4; diffs s3 s4 "3-again"
