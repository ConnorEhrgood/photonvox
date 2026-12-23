#!/usr/bin/env bash
# scripts/deploy.sh against fakes (no host reached):  scripts/tests/test_deploy.sh
# OPS-5 (December audit 2026-12-22): the deploy said "deployed" after a failed build, compared nothing with what then ran, and took no backup.
# The script runs from a small repository of its own. ssh runs the host's commands here, with /opt/photon moved under a temporary folder; docker
# is a fake that keeps, in files, the image each container runs and the commit each image was built from. FAIL names what goes wrong.
set -uo pipefail
cd "$(dirname "$0")/../.."
SRC=$PWD
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
export H=$TMP/host GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null
mkdir -p "$TMP/bin" "$TMP/photon-ui" "$TMP/repo"/{scripts,api,web/src,packages,deploy}
cp scripts/deploy.sh "$TMP/repo/scripts/"; cp docker-compose.yml docker-compose.prod.yml .dockerignore "$TMP/repo/"
for d in api web/src packages deploy; do echo x > "$TMP/repo/$d/x"; done
g() { git -C "$TMP/repo" -c user.name=t -c user.email=t@example.test "$@"; }
g init -q; g add -A; g commit -qm one
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=test -keyout "$TMP/key.pem" -out "$TMP/cert.pem" 2> /dev/null

cat > "$TMP/bin/ssh" <<'F'
#!/bin/bash
rw() { sed "s#/opt/photon#$H/opt/photon#g"; }
cmd=$(printf '%s' "${@: -1}" | rw); echo "ssh ${cmd//$'\n'/ }" >> "$H/calls"
if [[ $cmd == *" -s" ]]; then rw | bash -c "$cmd"; else bash -c "$cmd" < /dev/null; fi
F
cat > "$TMP/bin/docker" <<'F'
#!/bin/bash
echo "docker $*" >> "$H/calls"
label() { cat "$H/images/$1" 2>/dev/null; }                     # image -> commit
case "$*" in
  "network inspect"*) ;;
  "container inspect"*) [ -e "$H/run/${3}" ] ;;
  "inspect -f {{.Image}}"*) cat "$H/run/$4" ;;
  "inspect -f {{.State.Health.Status}}"*) if [[ $4 == *-web-1 ]]; then echo healthy; else cat "$H/health" 2> /dev/null || echo healthy; fi ;;
  "image inspect"*) [ -e "$H/tags/$3" ] ;;
  "inspect -f {{index"*) [ -e "$H/run/${*: -1}" ] || exit 1; label "$(cat "$H/run/${*: -1}")" ;;
  "tag "*) echo "$2" > "$H/tags/${3//\//_}" ;;
  "exec photonvox-db-1"*) [ "$FAIL" = dump ] && { echo "pg_dump: error" >&2; exit 1; }
                          [ "$FAIL" = emptydump ] || head -c 9000 /dev/urandom ;;
  *" build"*) echo "step 1"; [ "$FAIL" = build ] && { echo "the build broke here"; exit 1; }
              n=img-$RANDOM$RANDOM; [ "$FAIL" = oldimage ] && BUILD_SHA=
              echo "$BUILD_SHA" > "$H/images/$n"; echo "$n" > "$H/dev"; echo built ;;
  *" up -d"*) [ "$FAIL" = migrate ] && { echo "service migrate didn't complete"; exit 1; }
              for s in api worker monitor web; do cp "$H/dev" "$H/run/photonvox-$s-1"; done; touch "$H/run/photonvox-db-1"; echo started ;;
  *"app.manage busy"*) echo 0 ;;
  *" run --rm --no-deps -T worker python -m app.manage publish-hold") [ "$FAIL" = hold ] && { echo '{"no_phone_system": ["x"]}'; exit 1; }
      if grep -q '^PUBLISH_HOLD=.' "$H/opt/photon/vox/.env"; then echo '{"held": [{"organization": "x", "name": "the church"}]}'; else echo '{"held": []}'; fi ;;
  *"{{.Health}}' monitor"*|*"{{.Health}} monitor"*) echo healthy ;;
  *) ;;
esac
F
cat > "$TMP/bin/curl" <<'F'
#!/bin/bash
code=200; [ "$FAIL" = answer ] && [[ "$*" == *vox.photonind.com* ]] && code=502
for a in "$@"; do case "$a" in *%{http_code}*) printf '%b' "${a//%\{http_code\}/$code}";; esac; done
F
printf '#!/bin/bash\n[ "$FAIL" = vendored ] && exit 1; exit 0\n' > "$TMP/bin/node"
printf '#!/bin/bash\necho "rsync $*" >> "$H/calls"\n' > "$TMP/bin/rsync"
printf '#!/bin/bash\nexit 0\n' > "$TMP/bin/sleep"
chmod +x "$TMP"/bin/*
fail=0 n=0
host() {   # host [first]: a host with PhotonVox running at commit "old", or one before the first deploy
  rm -rf "$H"; mkdir -p "$H"/{run,images,tags} "$H/opt/photon/vox" "$H/opt/photon/secrets"; : > "$H/calls"
  echo "OPS_ALERT_EMAIL=x" > "$H/opt/photon/vox/.env"; cp "$TMP/cert.pem" "$H/opt/photon/secrets/backup-cert.pem"
  [ "${1:-}" = first ] && return 0
  echo old > "$H/images/img-old"; for s in api worker monitor web; do echo img-old > "$H/run/photonvox-$s-1"; done; touch "$H/run/photonvox-db-1"
}
deploy() { out=$(env PATH="$TMP/bin:$PATH" FAIL="${1:-}" VOX_HOST=fake bash "$TMP/repo/scripts/deploy.sh" 2>&1); code=$?; }
is() { n=$((n + 1)); local what=$1; shift; "$@" || { echo "FAIL: $what (exit $code)"; printf '%s\n' "$out" | tail -8 | sed 's/^/      /'; fail=1; }; }
says() { grep -qF -- "$1" <<<"$out"; }
not() { ! "$@"; }
dumps() { ls "$H/opt/photon/backups/vox-deploy" 2> /dev/null | wc -l; }
SHA=$(g rev-parse --short HEAD)

host; deploy
is "a good deploy ends in deployed" [ "$code" = 0 ]; is "  and says so" says "deployed $SHA"
is "  one sealed dump, named after the commit that ran" [ "$(ls "$H/opt/photon/backups/vox-deploy" | grep -c -- '-old.dump.enc$')" = 1 ]
is "  that only the key opens" [ "$(openssl cms -decrypt -binary -inform DER -in "$H"/opt/photon/backups/vox-deploy/*-old.dump.enc -inkey "$TMP/key.pem" -recip "$TMP/cert.pem" | wc -c)" = 9000 ]
is "  before anything was sent" [ "$(grep -nm1 'docker exec photonvox-db-1' "$H/calls" | cut -d: -f1)" -lt "$(grep -nm1 '^rsync' "$H/calls" | cut -d: -f1)" ]
is "  the images that ran are kept" [ "$(cat "$H/tags/photonvox-api:previous" "$H/tags/photonvox-web:previous" | sort -u)" = img-old ]
is "  the containers run the new one" [ "$(cat "$H/images/$(cat "$H/run/photonvox-api-1")")" = "$SHA" ]
is "  .env and its copies on the host are left alone" grep -q "^rsync -az --delete --exclude /\.env\* " "$H/calls"
rm "$H/tags/"*; deploy
is "the same commit again" [ "$code" = 0 ]; is "  keeps the older images as previous" [ -z "$(ls "$H/tags")" ]
for i in 1 2 3 4 5 6; do touch -d "-$i hour" "$H/opt/photon/backups/vox-deploy/2026010${i}T000000Z-x.dump.enc"; done; deploy
is "only the newest five dumps stay" [ "$(dumps)" = 5 ]

host; deploy
is "without a hold it says that nobody is held" says "nobody's: every phone system takes this version's changes"
is "  and asks nothing" not grep -q 'publish-hold' "$H/calls"
host; echo "PUBLISH_HOLD=x" >> "$H/opt/photon/vox/.env"; deploy
is "with one it says who is held" says "the church"; is "  and deploys" [ "$code" = 0 ]
host; echo "PUBLISH_HOLD=" >> "$H/opt/photon/vox/.env"; deploy          # an unset name in the command that was to write it
is "a line that holds nobody stops the deploy" [ "$code" != 0 ]; is "  and says why" says "the line is there and holds nobody"; is "  before the start" not grep -q ' up -d' "$H/calls"
host; echo "PUBLISH_HOLD=x" >> "$H/opt/photon/vox/.env"; deploy
is "  asked of the new build, before it starts" [ "$(grep -n 'publish-hold' "$H/calls" | tail -1 | cut -d: -f1)" -lt "$(grep -n ' up -d' "$H/calls" | tail -1 | cut -d: -f1)" ]

host; echo starting > "$H/health"; for s in api web; do echo img-good > "$H/tags/photonvox-$s:previous"; done; deploy      # migrations that failed: the API never ran, the web does
is "an API that is not healthy" [ "$code" = 0 ]; is "  never takes the place of the way back" [ "$(sort -u "$H/tags/photonvox-api:previous" "$H/tags/photonvox-web:previous")" = img-good ]
is "  and it says so" says "photonvox-api:previous stays what it was"; host; echo starting > "$H/health"; deploy
is "  but where there is none it is kept" [ "$(ls "$H/tags" | wc -l)" = 2 ]

host first; deploy
is "a first deploy has nothing to back up" [ "$code" = 0 ]; is "  and says so" says "nothing to back up"

stops() {   # stops <what fails> <what it says> <commands never reached> [way back]
  host; [ "$1" = hold ] && echo "PUBLISH_HOLD=x" >> "$H/opt/photon/vox/.env"; deploy "$1"
  is "$1: exits with an error" [ "$code" != 0 ]
  is "$1: never says deployed" not grep -q "^deployed" <<<"$out"
  is "$1: says why" says "$2"
  [ -z "$3" ] || is "$1: stops before $3" not grep -q "$3" "$H/calls"
  if [ "${4:-}" = back ]; then is "$1: gives the way back" says "IMAGE_TAG=previous"; else is "$1: the old version still runs" [ "$(cat "$H/run/photonvox-api-1")" = img-old ]; fi
}
stops dump      "NOT deployed: the database could not be backed up first" '^rsync'
stops emptydump "the dump is too small to be a database" '^rsync'
is "emptydump: leaves no half dump behind" [ "$(dumps)" = 0 ]
stops build     "the build broke here" ' up -d'
stops hold      "PUBLISH_HOLD in /opt/photon/vox/.env has an entry that holds nobody" ' up -d'
stops migrate   "service migrate didn't complete" 'monitor$' back
stops oldimage  "api runs an image without a commit, not $SHA" 'NEVER' back
stops answer    "but PhotonVox does not answer" 'NEVER' back
host; rm "$H/opt/photon/secrets/backup-cert.pem"; deploy
is "no certificate: no deploy" says "no backup certificate"; is "  and nothing sent" not grep -q '^rsync' "$H/calls"
echo y > "$TMP/repo/api/x"; host; deploy
is "a changed file is refused" says "commit first"; is "  before the host is reached" [ ! -s "$H/calls" ]
# What the images are compared by: the stack's own files put the commit on both.
is "docker-compose.yml labels the API's image" grep -qF 'org.opencontainers.image.revision: ${BUILD_SHA:-unknown}' "$SRC/docker-compose.yml"
is "web/Dockerfile labels the web image" grep -qF 'LABEL org.opencontainers.image.revision=$BUILD_SHA' "$SRC/web/Dockerfile"
[ $fail = 0 ] && echo "deploy.sh: $n checks ok"
exit $fail
