#!/usr/bin/env bash
# Builds the pinned coturn for the engines (December audit, DEP-4):   engine/coturn/build.sh <out folder>
# Debian 12's coturn is 4.6.1 and stays there: Debian lists CVE-2026-73214 (memory used up by anyone, over DTLS) as not fixed for bookworm and
# trixie, and about twenty other advisories are fixed only in later versions. This builds one version from coturn's own repository at one commit,
# and stops when the tag no longer names that commit. Run it on a Debian 12 machine with build-essential, git, pkg-config, libevent-dev and
# libssl-dev (the runner has them); the engines need nothing but the libraries Debian's own coturn brought (libevent, OpenSSL 3).
# It writes <out>/coturn-<version>.tar.gz (opt/coturn/<version>/bin/{turnserver,turnadmin,turnutils_*}) and its SHA-256, and starts the new
# server once on 127.0.0.1 with the engines' own configuration (engine/coturn/turnserver.conf.tmpl): it must take TLS and no DTLS.
# Only what an engine uses is built in: no database drivers, no Prometheus. Installing it, checking it and going back: docs/ENGINE-UPGRADE.md.
set -euo pipefail
VERSION=4.19.2                                       # 2026-11-18, the newest on 2026-12-22
COMMIT=32d62f3be6180bd9e870e5d5bb4c047075b4627c
OUT=${1:?usage: engine/coturn/build.sh <out folder>}; mkdir -p "$OUT"; OUT=$(cd "$OUT" && pwd)
cd "$(dirname "$0")"; HERE=$PWD
W=$(mktemp -d); PID=''
trap '[ -z "$PID" ] || kill "$PID" 2> /dev/null || true; rm -rf "$W"' EXIT
git -c advice.detachedHead=false clone -q --depth 1 -b "$VERSION" "${COTURN_REPO:-https://github.com/coturn/coturn.git}" "$W/src"
got=$(git -C "$W/src" rev-parse HEAD)
[ "$got" = "$COMMIT" ] || { echo "STOP: the tag $VERSION is $got, not the pinned $COMMIT: find out why before anything is built" >&2; exit 1; }
cd "$W/src"
for x in SQLITE PQ MYSQL MONGO HIREDIS PROMETHEUS SYSTEMD SCTP; do export "TURN_NO_$x=1"; done
./configure --prefix="/opt/coturn/$VERSION" > "$W/log" 2>&1 && make -j"$(nproc)" >> "$W/log" 2>&1 || { tail -n 30 "$W/log" >&2; exit 1; }

# One start with the engines' configuration, on a loopback address of its own.
IP=127.77.$((RANDOM % 250 + 1)).$((RANDOM % 250 + 2))
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 2 -subj /CN=build-check -keyout "$W/turn.key" -out "$W/turn.crt" 2> /dev/null
{ bash "$HERE/install.sh" --print-config "$IP" "$IP" | sed -e "s#/etc/coturn/tls#$W#" -e 's/^syslog$/log-file=stdout/'
  echo "static-auth-secret=build-check-only-$RANDOM$RANDOM$RANDOM"; echo "pidfile=$W/pid"; } > "$W/turnserver.conf"
bin/turnserver -c "$W/turnserver.conf" > "$W/run" 2>&1 & PID=$!
answers() { timeout 3 openssl s_client "$@" -connect "$IP:5349" < /dev/null 2> /dev/null | grep -q 'BEGIN CERTIFICATE'; }
for i in $(seq 1 20); do answers && break; [ "$i" != 20 ] || { echo "FAIL  no TLS answer with the engines' configuration" >&2; tail -n 20 "$W/run" >&2; exit 1; }; sleep 0.5; done
echo "ok    starts with the engines' configuration and answers TLS"
! answers -dtls1_2 || { echo "FAIL  it answers DTLS" >&2; exit 1; }
echo "ok    answers no DTLS"
echo "      settings of ours it no longer knows: $(sed -n 's/.*Bad configuration format: //p' "$W/run" | sort -u | paste -sd, - || true)"

mkdir -p "$W/pkg/opt/coturn/$VERSION/bin"
install -m 755 bin/turnserver bin/turnutils_uclient bin/turnutils_stunclient "$W/pkg/opt/coturn/$VERSION/bin/"
strip "$W/pkg/opt/coturn/$VERSION/bin/"*
echo "coturn $VERSION, commit $COMMIT, built $(date -u +%Y-%m-%dT%H:%M:%SZ) by engine/coturn/build.sh" > "$W/pkg/opt/coturn/$VERSION/BUILD"
echo "      libraries it needs: $(ldd "$W/pkg/opt/coturn/$VERSION/bin/turnserver" | awk '{ print $1 }' | grep -vE '^(linux-vdso|/lib64|libc\.|libm\.)' | paste -sd' ' -)"
f=$OUT/coturn-$VERSION.tar.gz
tar -C "$W/pkg" --owner=0 --group=0 -czf "$f" opt
( cd "$OUT" && sha256sum "$(basename "$f")" | tee "$(basename "$f").sha256" )
