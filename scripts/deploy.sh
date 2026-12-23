#!/usr/bin/env bash
# Ships the current commit to the Photon host and rebuilds PhotonVox there (docs/DEPLOY.md: the first deploy has one-time steps before this).
#   scripts/deploy.sh
# The host gets exactly a commit (git archive), never this folder's local files; its .env exists only there and is never overwritten or deleted.
# The shared proxy is not touched: PhotonVox's containers are recreated on vox-edge, where the proxy already is. Migrations run in the stack's
# one-shot `migrate` service before the API, the worker and the monitor start.
#
# It stops at the first thing that fails, on the host too, and says "deployed" only when every container runs this commit (December audit,
# OPS-5: the host's commands ended in a pipe, so a failed build still ended in "deployed"). Before anything is changed it keeps:
#   - the database as it is: /opt/photon/backups/vox-deploy/<UTC time>-<commit that runs now>.dump.enc, sealed to the backup certificate like the
#     nightly backup (backup-host.sh; the private key is not on the host), the newest five. No dump, no deploy;
#   - the images that run now, as photonvox-api:previous and photonvox-web:previous (a deploy of the same commit again leaves them alone, and so does
#     one after a deploy that failed: images whose containers are not both healthy never take the place of ones that were).
# After the build it asks the new version whom PUBLISH_HOLD in the host's .env holds (docs/DEPLOY.md, "Holding an organization's changes")
# and stops when an entry holds nobody, or the line is there and empty: a hold that was mistyped must be found before the version it is meant for starts.
# While the new version starts the old one is stopped already, during the migrations too (Compose replaces the containers first; seen on LXC 800,
# 2026-12-23): a migration that fails leaves PhotonVox's pages and API away until the way back is run. Calls go on.
# Way back, printed when a check fails: the previous images, without the migrate service (it does not know newer migrations; the old code runs
# on them as long as they only add). A migration that changed data needs the dump too.
set -euo pipefail
cd "$(dirname "$0")/.."
HOST=${VOX_HOST:-prod}; DEST=/opt/photon/vox
C="docker compose -f docker-compose.yml -f docker-compose.prod.yml"
# Runs a script (standard input) on the host with bash, stopping at the first failure, one inside a pipe included. What it runs must not read
# the script's input: `docker compose exec` gets < /dev/null.
on() { ssh "$HOST" "bash -euo pipefail -s"; }
[ -z "$(git status --porcelain)" ] || { echo "commit first: the host gets exactly a commit" >&2; exit 1; }
# the shared shell, sign-in and styles must be photon-ui's, unedited (fails when ../photon-ui is missing)
node ../photon-ui/scripts/sync-vendored.mjs web/src --css --base --auth --check
SHA=$(git rev-parse --short HEAD)
ssh "$HOST" "[ -f $DEST/.env ] && docker network inspect vox-edge > /dev/null" \
  || { echo "the host is not set up yet ($DEST/.env, the vox-edge network): docs/DEPLOY.md, the first deploy" >&2; exit 1; }
echo "== the database as it is, before anything changes"
on <<REMOTE || { echo "NOT deployed: the database could not be backed up first. Nothing was changed" >&2; exit 1; }
if ! docker container inspect photonvox-db-1 > /dev/null 2>&1; then echo "no database container yet (a first deploy): nothing to back up"; exit 0; fi
cert=/opt/photon/secrets/backup-cert.pem dir=/opt/photon/backups/vox-deploy
[ -s \$cert ] || { echo "no backup certificate at \$cert" >&2; exit 1; }
umask 077; mkdir -p \$dir
now=\$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' photonvox-api-1 2> /dev/null || true)
f=\$dir/\$(date -u +%Y%m%dT%H%M%SZ)-\${now:-unknown}.dump.enc
trap 'rm -f \$f.part' EXIT
docker exec photonvox-db-1 sh -c 'pg_dump -U "\$POSTGRES_USER" -d "\$POSTGRES_DB" --format=custom --no-owner' < /dev/null \\
  | openssl cms -encrypt -binary -stream -aes-256-cbc -outform DER -out \$f.part \$cert
[ "\$(stat -c %s \$f.part)" -gt 4096 ] || { echo "the dump is too small to be a database" >&2; exit 1; }
mv \$f.part \$f
echo "\$f (\$(du -h \$f | cut -f1))"
ls -1t \$dir/*.dump.enc | tail -n +6 | xargs -r rm -f
REMOTE
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
# The web image builds from this root (web/Dockerfile reads packages/calling/src); .dockerignore keeps .env and everything else out of its context.
git archive HEAD api web packages .dockerignore docker-compose.yml docker-compose.prod.yml deploy | tar -x -C "$TMP"
# --delete removes files the commit no longer has; .env and the copies kept beside it (.env.bak-…) are excluded, so they are never deleted (and
# --delete-excluded is never used).
rsync -az --delete --exclude '/.env*' "$TMP/" "$HOST:$DEST/"
# Build first, then wait until no version is being published before the worker is recreated (audit VOX-B-6): a publish cut off half-way
# leaves the phone system to be published again. An older image without `manage busy` cannot say: then the deploy goes ahead (as before).
echo "== the build"
on <<REMOTE || { echo "NOT deployed: the build failed, or the images that run now could not be kept (above). The version that ran before still runs" >&2; exit 1; }
runs=yes   # both, or neither: after migrations that failed the new web runs, and the API was never started
for s in api web; do
  docker container inspect photonvox-\$s-1 > /dev/null 2>&1 || continue
  for i in \$(seq 1 30); do h=\$(docker inspect -f '{{.State.Health.Status}}' photonvox-\$s-1 2> /dev/null || true); [ "\$h" = starting ] || break; sleep 3; done
  [ "\$h" = healthy ] || { runs=no; echo "\$s is not healthy now"; }
done
for s in api web; do   # the images in use, not the :dev tag, which a deploy that failed later has already moved
  img=\$(docker inspect -f '{{.Image}}' photonvox-\$s-1 2> /dev/null) || continue
  # Kept now or never: once the build below moves the tag, a newer Docker drops the image, though its container still runs (seen on LXC 800, 2026-12-23).
  if [ \$runs = no ] && docker image inspect photonvox-\$s:previous > /dev/null 2>&1; then echo "photonvox-\$s:previous stays what it was"; continue; fi
  [ "\$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' photonvox-\$s-1)" = "$SHA" ] || docker tag "\$img" photonvox-\$s:previous
done
cd $DEST; log=\$(mktemp); trap 'rm -f \$log' EXIT
BUILD_SHA=$SHA $C build < /dev/null > \$log 2>&1 || { tail -n 40 \$log >&2; exit 1; }
tail -n 3 \$log
REMOTE
echo "== whose changes are held (PUBLISH_HOLD)"
on <<REMOTE || { echo "NOT deployed: PUBLISH_HOLD in $DEST/.env has an entry that holds nobody, holds nobody at all, or could not be read (above). The version that ran before still runs" >&2; exit 1; }
cd $DEST
if ! grep -q '^PUBLISH_HOLD=' .env; then echo "nobody's: every phone system takes this version's changes with its next publish, whoever publishes"; exit 0; fi
held=\$($C run --rm --no-deps -T worker python -m app.manage publish-hold < /dev/null) || { echo "\$held" >&2; exit 1; }
echo "\$held"
grep -q '"organization"' <<< "\$held" || { echo "the line is there and holds nobody: write whom, or take the line out" >&2; exit 1; }
REMOTE
for i in $(seq 1 60); do
  n=$(ssh "$HOST" "cd $DEST && $C exec -T worker python -m app.manage busy" 2>/dev/null) || { echo "the running worker cannot say whether it is publishing: going ahead"; break; }
  [ "$n" = 0 ] && break
  echo "waiting: $n version(s) queued or being published"; sleep 5
done
back() {
  echo "Way back to the version that ran before (look first: '$C logs --tail 100' in $DEST on $HOST):" >&2
  echo "  ssh $HOST \"cd $DEST && IMAGE_TAG=previous $C up -d --no-build --no-deps api worker monitor web\"" >&2
}
echo "== the new version starts"
on <<REMOTE || { echo "NOT deployed: the new version did not start (above)" >&2; back; exit 1; }
cd $DEST; log=\$(mktemp); trap 'rm -f \$log' EXIT
BUILD_SHA=$SHA $C up -d --remove-orphans < /dev/null > \$log 2>&1 \\
  || { tail -n 40 \$log >&2; $C logs --no-log-prefix --tail 40 migrate < /dev/null >&2 || true; exit 1; }
tail -n 8 \$log; $C ps --format '{{.Service}} {{.State}} {{.Health}}' < /dev/null
REMOTE
# What runs is what was sent: every container's image names the commit it was built from (docker-compose.yml's build labels, web/Dockerfile).
on <<REMOTE || { echo "NOT deployed: a container does not run $SHA (above)" >&2; back; exit 1; }
bad=0
for s in api worker monitor web; do
  v=\$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' photonvox-\$s-1 2> /dev/null || echo "no container")
  [ "\$v" = "$SHA" ] || { echo "\$s runs \${v:-an image without a commit}, not $SHA" >&2; bad=1; }
done
exit \$bad
REMOTE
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
UP=1
for u in https://api.vox.photonind.com/healthz https://vox.photonind.com/; do
  code=000
  for i in $(seq 1 20); do code=$(curl -s -o /dev/null -w '%{http_code}' "$u" || true); [ "$code" = 200 ] && break; sleep 3; done
  echo "$u $code"; [ "$code" = 200 ] || UP=0
done
# The proxy serves every Photon product: they must still answer.
for u in https://board.photonind.com/ https://account.photonind.com/ https://console.photonind.com/; do curl -s -o /dev/null -w "$u %{http_code}\n" "$u"; done
[ $UP = 1 ] || { echo "$SHA runs on $HOST, but PhotonVox does not answer (above)" >&2; back; exit 1; }
[ "$MONITOR" = healthy ] || { echo "deployed $SHA, but the monitor is not healthy" >&2; exit 1; }
echo "deployed $SHA"
