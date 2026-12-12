#!/usr/bin/env bash
# Builds vox-gateway reproducibly (docs/A1-PLAN.md §10.1, §15.1 "static -trimpath build"): static (CGO_ENABLED=0), no VCS stamp, no local
# paths, symbols stripped, the version from the commit. The same commit gives the same bytes, so `install.sh` can compare SHA-256 on both
# sides and L1 can rebuild what is installed.
#   scripts/build.sh [out]     out defaults to gateway/bin/vox-gateway; prints "<sha256>  <out>"
# GO names the go binary (default ~/.local/go1.27.5/bin/go, D18); VERSION overrides the commit (default: git rev-parse --short=12 HEAD,
# with -dirty when the gateway's files differ from it).
set -euo pipefail
cd "$(dirname "$0")/.."
GO=${GO:-$HOME/.local/go1.27.5/bin/go}
OUT=${1:-bin/vox-gateway}
want=go1.27.5
"$GO" version | grep -q " $want " || { echo "build.sh needs Go $want at $GO; found: $("$GO" version 2>&1)" >&2; exit 1; }
if [ -z "${VERSION:-}" ]; then
  VERSION=$(git rev-parse --short=12 HEAD 2>/dev/null || echo unknown)
  if [ -n "$(git status --porcelain -- . 2>/dev/null)" ]; then VERSION="$VERSION-dirty"; fi
fi
[[ $VERSION =~ ^[A-Za-z0-9._-]{1,40}$ ]] || { echo "build.sh: VERSION must be 1-40 of [A-Za-z0-9._-]" >&2; exit 2; }
mkdir -p "$(dirname "$OUT")"
CGO_ENABLED=0 GOOS=${GOOS:-linux} GOARCH=${GOARCH:-amd64} GOTOOLCHAIN=local GOFLAGS=-buildvcs=false \
  "$GO" build -trimpath -ldflags "-s -w -buildid= -X github.com/ConnorEhrgood/photonvox/gateway/internal/config.Version=$VERSION" \
  -o "$OUT" ./cmd/vox-gateway
sha256sum "$OUT"
