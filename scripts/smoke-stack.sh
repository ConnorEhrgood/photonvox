#!/usr/bin/env bash
# Boot the whole stack (docker-compose.yml) on LXC 800 in a throwaway Compose project, check it from outside, and take everything away again:
# containers, the database volume, the network and the images it built. Never prunes Docker globally (LXC 800 is shared and short of disk).
#   scripts/smoke-stack.sh
#   VOX_TEST_PROJECT=photonvox-test-p4 scripts/smoke-stack.sh      a run of its own, beside other runs (in /root/vox-test/p4)
# VOX_TEST_PROJECT  the Compose project; it must match ^photonvox-test(-[a-z0-9]+)?$ (default photonvox-test-smoke, so it never meets a test
#                   run's default photonvox-test). It also names the images (photonvox-api:<project>, photonvox-web:<project>), the
#                   database container, the upload and the ports, so runs with different projects never touch each other. A test run
#                   (scripts/remote-test.sh) and a smoke run must not use the same project at the same time.
# VOX_TEST_DIR      the folder on LXC 800, removed afterwards; it must be under /root/vox-test/ and not /root/vox-test/sipp (scripts/sipp.sh).
#                   Its default follows the project as in remote-test.sh: /root/vox-test/<name> for photonvox-test-<name> (so
#                   /root/vox-test/smoke by default), /root/vox-test/suite for photonvox-test.
# The run passes only if it ends with "smoke: every check passed", so a run cut short can never pass silently.
# Ships api/, web/, packages/ and the root .dockerignore: the web image builds from the repo root, as in production (docs/A1-PLAN.md P0).
# Checks the API, the web app, and the worker and the monitor healthy beside each other (the monitor's pass written to monitor_state).
# Passwords are made on LXC 800 for this run only and never printed. The stack runs as "development" (no directory to connect to yet).
# The web image is built with a made-up gateway origin, so the run can check what the browser softphone needs from it (docs/A1-PLAN.md P10):
# the microphone for the page itself, the gateway in connect-src, and no trace of the development-only fake engine in the bundle.
set -euo pipefail
cd "$(dirname "$0")/.."
HOST=${VOX_TEST_SSH:-lxc800}
PROJECT=${VOX_TEST_PROJECT:-photonvox-test-smoke}
# Never production (audit VOX-B-15): this removes $DIR, a compose project's volumes and two images on the host it is given.
case "$HOST" in prod|*144.202.2.169*) echo "refused: $HOST is production" >&2; exit 1;; esac
[[ $PROJECT =~ ^photonvox-test(-[a-z0-9]+)?$ ]] || { echo "refused: VOX_TEST_PROJECT must match ^photonvox-test(-[a-z0-9]+)?\$" >&2; exit 1; }
NAME=${PROJECT#photonvox-test}; NAME=${NAME#-}
DIR=${VOX_TEST_DIR:-/root/vox-test/${NAME:-suite}}
[[ $DIR =~ ^/root/vox-test(/[A-Za-z0-9][A-Za-z0-9._-]*)+$ ]] || { echo "refused: VOX_TEST_DIR must be a folder under /root/vox-test/" >&2; exit 1; }
case "$DIR" in /root/vox-test/sipp|/root/vox-test/sipp/*) echo "refused: VOX_TEST_DIR $DIR belongs to scripts/sipp.sh" >&2; exit 1;; esac
# Ports from the project's name, so runs with different projects do not collide: the API on an even port in 18200-19198, the web on the next.
N=$(( $(printf '%s' "$PROJECT" | cksum | cut -d' ' -f1) % 500 ))
PORT=$((18200 + 2 * N)); WEB_PORT=$((PORT + 1))
GATEWAY=wss://gateway.smoke.test:8443          # made up: nothing connects to it, the web image only names it in its CSP
ssh "$HOST" 'test ! -e /opt/photon' || { echo "refused: $HOST has /opt/photon (a production host), or did not answer" >&2; exit 1; }
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
tar --exclude='__pycache__' --exclude='.pytest_cache' --exclude='.env' --exclude=node_modules --exclude=coverage --exclude=dist \
    --exclude=screenshots -czf "$TMP/smoke.tgz" api web packages .dockerignore docker-compose.yml .env.example
# The steps over there go as a file, never on ssh's stdin: `docker compose exec` passes its stdin on, so it would swallow the rest of a
# script fed through `bash -s` and end the run early with a false success.
cat > "$TMP/smoke.sh" <<REMOTE
set -euo pipefail
rm -f /tmp/$PROJECT-smoke.sh
if ss -Hltn "( sport = :$PORT or sport = :$WEB_PORT )" 2>/dev/null | grep -q .; then
  echo "ports $PORT or $WEB_PORT are in use on $HOST: is another run of $PROJECT up?" >&2; rm -f /tmp/$PROJECT-smoke.tgz; exit 1
fi
rm -rf $DIR && mkdir -p $DIR && tar -xzf /tmp/$PROJECT-smoke.tgz -C $DIR && rm -f /tmp/$PROJECT-smoke.tgz && cd $DIR
umask 077
{ grep -v '^\(POSTGRES_PASSWORD\|APP_DB_PASSWORD\|SYSTEM_DB_PASSWORD\|OIDC_AUDIENCE\|VITE_GATEWAY_ORIGINS\)=' .env.example
  echo "POSTGRES_PASSWORD=\$(openssl rand -hex 24)"; echo "APP_DB_PASSWORD=\$(openssl rand -hex 24)"; echo "SYSTEM_DB_PASSWORD=\$(openssl rand -hex 24)"
  echo "OIDC_AUDIENCE=smoke"; echo "ENVIRONMENT=development"; echo "API_PORT=$PORT"; echo "WEB_PORT=$WEB_PORT"; echo "IMAGE_TAG=$PROJECT"
  echo "DIRECTORY_URL="; echo "DB_HOST=$PROJECT-db-1"; echo "VITE_GATEWAY_ORIGINS=$GATEWAY"; } > .env
cleanup() { docker compose -p $PROJECT down -v --remove-orphans >/dev/null 2>&1 || true; docker image rm photonvox-api:$PROJECT photonvox-web:$PROJECT >/dev/null 2>&1 || true; rm -rf $DIR; }
trap cleanup EXIT
docker compose -p $PROJECT up -d --build --quiet-pull >build.log 2>&1 || { tail -30 build.log; exit 1; }
ok=0
for i in \$(seq 1 60); do
  if curl -fsS http://127.0.0.1:$PORT/healthz >/dev/null 2>&1 && curl -fsS http://127.0.0.1:$PORT/readyz >/dev/null 2>&1; then ok=1; break; fi
  sleep 2
done
web_ok=0
for i in \$(seq 1 30); do
  if docker compose -p $PROJECT exec -T web wget -q -O /dev/null http://127.0.0.1:8080/ >/dev/null 2>&1; then web_ok=1; break; fi
  sleep 2
done
echo "healthz: \$(curl -sS http://127.0.0.1:$PORT/healthz)"
echo "readyz:  \$(curl -sS http://127.0.0.1:$PORT/readyz)"
echo "me without a token: \$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:$PORT/me)"
echo "migration: \$(docker compose -p $PROJECT ps -a --format '{{.Service}} {{.State}} {{.ExitCode}}' | grep '^migrate')"
# The web image, built from the repo root: nginx answers on 8080 inside its container and on WEB_PORT outside, with the security headers.
web_code=\$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:$WEB_PORT/ || true)
web_index=\$(curl -s http://127.0.0.1:$WEB_PORT/ | grep -c 'id=.root.' || true)
web_headers=\$(curl -sI http://127.0.0.1:$WEB_PORT/ | grep -ci '^\(content-security-policy\|permissions-policy\|x-frame-options\):' || true)
# The browser softphone (docs/A1-PLAN.md §13.4): the page may use the microphone itself (and nothing else may), connect-src names the build's
# gateway, and the bundle carries the real calling code (its subprotocol) but nothing of src/calling/fakeEngine.ts (its FAKE_MARK).
web_mic=\$(curl -sI http://127.0.0.1:$WEB_PORT/ | grep -i '^permissions-policy:' | grep -c 'microphone=(self)' || true)
web_gateway=\$(curl -sI http://127.0.0.1:$WEB_PORT/ | grep -i '^content-security-policy:' | grep -c "connect-src [^;]*$GATEWAY" || true)
web_calling=\$(docker compose -p $PROJECT exec -T web grep -rlF 'photonvox.calling.v1' /usr/share/nginx/html 2>/dev/null | wc -l || true)
web_fake=\$(docker compose -p $PROJECT exec -T web grep -rlF 'photonvox-fake-calling' /usr/share/nginx/html 2>/dev/null | wc -l || true)
echo "web on 8080 (inside): \$([ \$web_ok = 1 ] && echo answers || echo 'no answer')"
echo "web from outside: \$web_code  index: \$web_index  security headers: \$web_headers of 3"
echo "softphone: microphone=(self): \$web_mic  gateway in connect-src: \$web_gateway  files with the calling code: \$web_calling  files with the fake engine: \$web_fake"
# The worker and the monitor beside it (docs/STEP5-PLAN.md WP5): each healthy (its heartbeat file fresh), and the monitor has written its
# pass to monitor_state as vox_system. Their first healthcheck runs 30 s after they start.
health() { docker compose -p $PROJECT ps --format '{{.Health}}' "\$1" 2>/dev/null; }
for i in \$(seq 1 45); do
  [ "\$(health worker)" = healthy ] && [ "\$(health monitor)" = healthy ] && break
  sleep 2
done
docker compose -p $PROJECT ps --format '{{.Service}} {{.State}} {{.Health}}'
beat=\$(docker compose -p $PROJECT exec -T db psql -U photonvox -d photonvox -tAc "select count(*) from monitor_state where last_cycle_at > now() - interval '2 minutes'" < /dev/null | tr -d '[:space:]' || true)
echo "monitor: \$(health monitor), its last pass written: \$beat  lock held: \$(docker compose -p $PROJECT exec -T db psql -U photonvox -d photonvox -tAc "select count(*) from pg_locks where locktype = 'advisory'" < /dev/null | tr -d '[:space:]')"
echo "monitor user: \$(docker compose -p $PROJECT exec -T monitor id -u)  read-only root: \$(docker compose -p $PROJECT exec -T monitor sh -c 'touch /app/x 2>&1 || true' | grep -c 'Read-only')"
docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' \$(docker compose -p $PROJECT ps -q worker monitor api)
echo "api user: \$(docker compose -p $PROJECT exec -T api id -u)  read-only root: \$(docker compose -p $PROJECT exec -T api sh -c 'touch /app/x 2>&1 || true' | grep -c 'Read-only')"
echo "web user: \$(docker compose -p $PROJECT exec -T web id -u)  read-only root: \$(docker compose -p $PROJECT exec -T web sh -c 'touch /usr/share/nginx/html/x 2>&1 || true' | grep -c 'Read-only')"
[ \$ok = 1 ] || { docker compose -p $PROJECT logs --tail 40 api; exit 1; }
[ "\$(health worker)" = healthy ] && [ "\$(health monitor)" = healthy ] && [ "\$beat" = 1 ] \\
  || { echo "the worker or the monitor is not healthy" >&2; docker compose -p $PROJECT logs --tail 40 worker monitor; exit 1; }
[ \$web_ok = 1 ] && [ "\$web_code" = 200 ] && [ "\$web_index" = 1 ] && [ "\$web_headers" = 3 ] \\
  || { echo "the web check failed" >&2; docker compose -p $PROJECT logs --tail 40 web; exit 1; }
[ "\$web_mic" = 1 ] && [ "\$web_gateway" = 1 ] && [ "\$web_calling" -ge 1 ] && [ "\$web_fake" = 0 ] \\
  || { echo "the softphone check failed" >&2; exit 1; }
echo "smoke: every check passed"
REMOTE
scp -q "$TMP/smoke.tgz" "$HOST":/tmp/$PROJECT-smoke.tgz
scp -q "$TMP/smoke.sh" "$HOST":/tmp/$PROJECT-smoke.sh
rc=0
ssh -n "$HOST" "bash /tmp/$PROJECT-smoke.sh" | tee "$TMP/smoke.out" || rc=$?
[ "$rc" = 0 ] || exit "$rc"
# A status of 0 is not enough: the first version of this script ended early with 0 and printed nothing (see the note above smoke.sh).
grep -qx 'smoke: every check passed' "$TMP/smoke.out" \
  || { echo "failed: the smoke run ended without its last line (smoke: every check passed)" >&2; exit 1; }
