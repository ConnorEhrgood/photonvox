#!/usr/bin/env bash
# Run the backend suite on LXC 800 (Docker lives there, not on the runner).
#   scripts/remote-test.sh [pytest args]            e.g. scripts/remote-test.sh tests/api/test_rls.py -x
#   COVERAGE=1 scripts/remote-test.sh               with a branch-coverage report and the critical-module check
#   VOX_TEST_DIR=/root/vox-test/p2 VOX_TEST_PROJECT=photonvox-test-p2 scripts/remote-test.sh      a run of its own, beside other runs
# VOX_TEST_DIR      the folder on LXC 800 (default /root/vox-test/suite); it must be under /root/vox-test/ and is replaced on each run.
# VOX_TEST_PROJECT  the Compose project (default photonvox-test); it must match ^photonvox-test(-[a-z0-9]+)?$. It names everything the run
#                   makes over there: the containers, the network, the test image (<project>-tests), the uploads in /tmp and the systemd unit.
# Two runs at once need both a folder and a project of their own. Each run takes everything down afterwards (containers, the throwaway
# database, the network). LXC 800 is shared and short of disk: this never prunes Docker globally; the test image is kept so the next run is
# quick (remove it with `docker image rm <project>-tests`, e.g. photonvox-test-tests, when done for a while).
set -euo pipefail
cd "$(dirname "$0")/.."
HOST=${VOX_TEST_SSH:-lxc800}
DIR=${VOX_TEST_DIR:-/root/vox-test/suite}     # its own subfolder: /root/vox-test/sipp (scripts/sipp.sh) lives beside it
PROJECT=${VOX_TEST_PROJECT:-photonvox-test}
# Never production (audit VOX-B-15): this removes $DIR and a compose project's volumes on the host it is given.
case "$HOST" in prod|*144.202.2.169*) echo "refused: $HOST is production" >&2; exit 1;; esac
[[ $DIR =~ ^/root/vox-test(/[A-Za-z0-9][A-Za-z0-9._-]*)+$ ]] || { echo "refused: VOX_TEST_DIR must be a folder under /root/vox-test/" >&2; exit 1; }
[[ $PROJECT =~ ^photonvox-test(-[a-z0-9]+)?$ ]] || { echo "refused: VOX_TEST_PROJECT must match ^photonvox-test(-[a-z0-9]+)?\$" >&2; exit 1; }
ssh "$HOST" 'test ! -e /opt/photon' || { echo "refused: $HOST has /opt/photon (a production host), or did not answer" >&2; exit 1; }
ARGS="$(printf '%q ' "$@")"       # keeps quoting intact (-k "a or b") through the remote shell
if [ "${COVERAGE:-}" = 1 ]; then PYTEST="sh -c 'pytest --cov=app --cov-branch --cov-report=term-missing:skip-covered --cov-report=json:/tmp/cov.json $ARGS && python tests/check_critical.py /tmp/cov.json'"; else PYTEST="pytest $ARGS"; fi

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
tar --exclude='.venv' --exclude='__pycache__' --exclude='.pytest_cache' --exclude='.coverage' --exclude='.env' -czf "$TMP/vox-test.tgz" api contract docker-compose.test.yml
# The staging build test's connection details travel in a file only root can read, removed after the run (never on a command line).
if [ "${VOX_STAGING_E2E:-}" = 1 ]; then
  # Shell-quoted (%q): the file is sourced over there, and a value may hold "|", "$" or spaces (the retire list does).
  (umask 077; for v in VOX_STAGING_E2E VOX_STAGING_DB_URL VOX_STAGING_AGENT_URL VOX_STAGING_AGENT_SECRET VOX_STAGING_TAKEOVER VOX_STAGING_DOMAIN \
                       VOX_STAGING_GATEWAY VOX_STAGING_RW_URL VOX_STAGING_PROTECT VOX_STAGING_RETIRE VOX_STAGING_UNDO; do
     printf '%s=%q\n' "$v" "${!v:-}"; done > "$TMP/staging.env")
fi
cat > "$TMP/run.sh" <<RUN
#!/bin/bash
cd $DIR
rm -f run.done run.out
if [ -f staging.env ]; then set -a; . ./staging.env; set +a; rm -f staging.env; fi
if docker compose -p $PROJECT -f docker-compose.test.yml build --quiet tests > build.out 2>&1; then
  docker compose -p $PROJECT -f docker-compose.test.yml run --rm tests $PYTEST > run.out 2>&1
else
  cp build.out run.out; false
fi
echo \$? > run.done
docker compose -p $PROJECT -f docker-compose.test.yml down -v --remove-orphans > /dev/null 2>&1
RUN
scp -q "$TMP/vox-test.tgz" "$HOST":/tmp/$PROJECT.tgz
scp -q "$TMP/run.sh" "$HOST":/tmp/$PROJECT-run.sh
[ -f "$TMP/staging.env" ] && scp -q -p "$TMP/staging.env" "$HOST":/tmp/$PROJECT-staging.env
ssh "$HOST" "rm -rf $DIR && mkdir -p $DIR && tar -xzf /tmp/$PROJECT.tgz -C $DIR && rm -f /tmp/$PROJECT.tgz && mv /tmp/$PROJECT-run.sh $DIR/run.sh && { [ ! -f /tmp/$PROJECT-staging.env ] || mv /tmp/$PROJECT-staging.env $DIR/staging.env; } && systemd-run --unit=$PROJECT-\$(date +%s) --collect bash $DIR/run.sh" > /dev/null
for _ in $(seq 1 240); do
  sleep 5
  if ssh "$HOST" test -f $DIR/run.done 2>/dev/null; then
    ssh "$HOST" cat $DIR/run.out
    exit "$(ssh "$HOST" cat $DIR/run.done)"
  fi
done
echo "timed out waiting for tests" >&2
exit 1
