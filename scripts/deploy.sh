#!/usr/bin/env bash
# Ships the current commit to the Photon host and rebuilds PhotonVox there (docs/DEPLOY.md: the first deploy has one-time steps before this).
#   scripts/deploy.sh
# The host gets exactly a commit (git archive), never this folder's local files; its .env exists only there and is never overwritten or deleted.
# The shared proxy is not touched: PhotonVox's containers are recreated on vox-edge, where the proxy already is. Migrations run in the stack's
# one-shot `migrate` service before the API, the worker and the monitor start.
set -euo pipefail
cd "$(dirname "$0")/.."
HOST=${VOX_HOST:-prod}; DEST=/opt/photon/vox
C="docker compose -f docker-compose.yml -f docker-compose.prod.yml"
[ -z "$(git status --porcelain)" ] || { echo "commit first: the host gets exactly a commit" >&2; exit 1; }
# the shared shell, sign-in and styles must be photon-ui's, unedited (fails when ../photon-ui is missing)
node ../photon-ui/scripts/sync-vendored.mjs web/src --css --base --auth --check
SHA=$(git rev-parse --short HEAD)
ssh "$HOST" "[ -f $DEST/.env ] && docker network inspect vox-edge > /dev/null" \
  || { echo "the host is not set up yet ($DEST/.env, the vox-edge network): docs/DEPLOY.md, the first deploy" >&2; exit 1; }
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
# The web image builds from this root (web/Dockerfile reads packages/calling/src); .dockerignore keeps .env and everything else out of its context.
git archive HEAD api web packages .dockerignore docker-compose.yml docker-compose.prod.yml deploy | tar -x -C "$TMP"
# --delete removes files the commit no longer has; .env is excluded, so it is never deleted (and --delete-excluded is never used).
rsync -az --delete --exclude .env "$TMP/" "$HOST:$DEST/"
# Build first, then wait until no version is being published before the worker is recreated (audit VOX-B-6): a publish cut off half-way
# leaves the phone system to be published again. An older image without `manage busy` cannot say: then the deploy goes ahead (as before).
ssh "$HOST" "cd $DEST && BUILD_SHA=$SHA $C build 2>&1 | tail -3"
for i in $(seq 1 60); do
  n=$(ssh "$HOST" "cd $DEST && $C exec -T worker python -m app.manage busy" 2>/dev/null) || { echo "the running worker cannot say whether it is publishing: going ahead"; break; }
  [ "$n" = 0 ] && break
  echo "waiting: $n version(s) queued or being published"; sleep 5
done
ssh "$HOST" "cd $DEST && BUILD_SHA=$SHA $C up -d --build --remove-orphans 2>&1 | tail -8 && $C ps --format '{{.Service}} {{.State}} {{.Health}}'"
# The monitor (docs/STEP5-PLAN.md decision 1) needs no wait before it is recreated: what its next pass needs is in the database, and its
# advisory lock passes to the new container when the old one stops. It is healthy once it has made passes (its first healthcheck runs 30 s
# after it starts). One that is not healthy within two minutes fails the deploy (after the checks below, the stack being up): the worker's
# watchdog tells staff only where OPS_ALERT_EMAIL is set, so the deploy says so too (whether it is set, never its value).
MONITOR=unknown
for i in $(seq 1 24); do MONITOR=$(ssh "$HOST" "cd $DEST && $C ps --format '{{.Health}}' monitor" || true); [ "$MONITOR" = healthy ] && break; sleep 5; done
ssh "$HOST" "cd $DEST && $C ps --format '{{.Service}} {{.State}} {{.Health}}' monitor"
[ "$MONITOR" = healthy ] || echo "WARNING: the monitor is not healthy after two minutes ($MONITOR): look at '$C logs --tail 100 monitor' on $HOST" >&2
ssh "$HOST" "grep -Eq '^OPS_ALERT_EMAIL=.+' $DEST/.env" \
  || echo "WARNING: OPS_ALERT_EMAIL is not set in $DEST/.env: nobody is emailed when monitoring stops (docs/STEP5-PLAN.md §9 #1)" >&2
for i in $(seq 1 20); do curl -fsS -o /dev/null https://api.vox.photonind.com/healthz && break; sleep 3; done
curl -s -o /dev/null -w "api %{http_code}\n" https://api.vox.photonind.com/healthz
curl -s -o /dev/null -w "web %{http_code}\n" https://vox.photonind.com/
# The proxy serves every Photon product: they must still answer.
for u in https://board.photonind.com/ https://account.photonind.com/ https://console.photonind.com/; do curl -s -o /dev/null -w "$u %{http_code}\n" "$u"; done
[ "$MONITOR" = healthy ] || { echo "deployed $SHA, but the monitor is not healthy" >&2; exit 1; }
echo "deployed $SHA"
