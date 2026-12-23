#!/usr/bin/env bash
# Rebuilds api/requirements.lock and api/requirements-dev.lock: every package the API image and the test image install, by exact version and hash
# (December audit VOX-A-10: two builds of one commit install the same files, or fail). Run it when requirements.txt or requirements-dev.txt changes,
# look at the difference, run the tests, and commit the result.
#   scripts/relock.sh              keeps every version already locked that still fits
#   scripts/relock.sh --upgrade    the newest version of everything that is not pinned in requirements*.txt
# It resolves for the image's Python (api/Dockerfile) with uv, in a virtual environment of its own that is removed again. No Docker, no host.
set -euo pipefail
cd "$(dirname "$0")/../api"
UV=0.14.0
PY=$(sed -nE 's/^FROM python:([0-9]+\.[0-9]+)\..*/\1/p' Dockerfile | head -1)
[ -n "$PY" ] || { echo "api/Dockerfile names no Python version" >&2; exit 1; }
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
python3 -m venv "$TMP/venv" && "$TMP/venv/bin/pip" -q install --disable-pip-version-check "uv==$UV"
lock() {   # lock <source> <lock file> [uv arguments]
  local from=$1 to=$2; shift 2
  "$TMP/venv/bin/uv" pip compile -q --generate-hashes --no-header --python-version "$PY" --python-platform x86_64-manylinux_2_28 "$@" -o "$to" "$from"
  { echo "# Every package by exact version and hash, made from $from by scripts/relock.sh: never edited by hand."; cat "$to"; } > "$TMP/out" && cat "$TMP/out" > "$to"
  echo "api/$to: $(grep -cE '^[A-Za-z0-9]' "$to") packages"
}
lock requirements.txt requirements.lock "$@"
lock requirements-dev.txt requirements-dev.lock -c requirements.lock "$@"
