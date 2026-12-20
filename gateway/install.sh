#!/usr/bin/env bash
# Install or update vox-gateway on an engine (docs/A1-PLAN.md §12.5), run by the lead from the runner:
#   gateway/install.sh <user@host> <ssh key> [--admin ip:port] [--public ip:port] [--env file] [--binary file] [--test-cert]
#                      [--fcm-service-account file] [--when-idle[=10m] | --now]
#   gateway/install.sh <user@host> <ssh key> --rollback [--when-idle[=10m] | --now]
#   e.g. gateway/scripts/build.sh && gateway/install.sh root@10.10.0.60 ~/.ssh/vox_staging --admin 10.10.0.60:8782 \
#          --public 10.10.0.60:8443 --test-cert --now                                                   (staging, L1)
# Copies agent/install.sh's rules (audit VOX-B-7):
#   - Everything given is checked here first, and nothing on the engine changes when a check fails: the arguments; the secret files on this
#     machine; the settings, by the gateway binary's own `-check` run here over them with stand-in credentials.
#   - A first install (the engine has no /etc/vox-gateway.env) writes the settings from --env (default engine/staging/vox-gateway.env), with
#     --admin and --public replacing the listeners (and --public the names devices dial). An update keeps the engine's file and changes only
#     the lines named on the command line, and says so; --env is refused then.
#   - Credentials (§10.2) go to /etc/vox-gateway/credentials/ (root, 0700; each file 0600), sent on ssh's input, never on a command line,
#     never printed. A file already on the engine is kept:
#       secret        the gateway secret, made once on this machine in ~/.config/photonvox/gateway-<host>.secret (0600): vox-api's
#                     `manage set-gateway` reads the same file (scripts/dev-stack.sh seed-a1). The engine's copy is compared with it by
#                     hash, on the engine, and a difference is reported (never shown).
#       agent-secret  vox-agent's gateway-only secret (P8): ~/.config/photonvox/agent-gateway-<host>.secret, the file `agent/install.sh
#                     --gateway` gives the agent; made here if that ran first neither (it then uses this one). Never the agent's main one.
#       turn-secret   coturn's shared secret, which engine/coturn/install.sh writes there itself; kept. When it is missing, it is written
#                     from ~/.config/photonvox/turn-<host>.secret, and without either the install stops: install coturn first.
#       tls.crt/key   the public listener's pair (D21: TLS always). --test-cert makes a self-signed P-256 certificate for the --public
#                     address on the engine when there is none (staging); the key never leaves the engine. Without it, a pair must be there.
#                     Its SPKI pin (not a secret) is printed and kept in ~/.config/photonvox/gateway-<host>.pin for the headless devices
#                     (engine/staging/a1/device.mjs: --ignore-certificate-errors-spki-list).
#       previous-secret  only by hand, during a rotation; while it is there the unit loads it (a drop-in), otherwise not.
#       fcm-service-account  (A3, optional) the Firebase service account key file (JSON) the gateway signs its push access token with: it wakes
#                     an Android app that is closed for a call (docs/A3-ANDROID.md). Given with --fcm-service-account <file>; checked here first
#                     by the gateway's own `-check` (a file that is not a service account key stops everything, nothing on the engine changes),
#                     then written to /etc/vox-gateway/credentials/fcm-service-account (root, 0600) on ssh's input: its content is never printed,
#                     logged or put on a command line, and the file named stays where it is. One already there is kept when it is the same, and
#                     replaced when it differs (the old one is kept beside it as fcm-service-account.old-<time>, 0600). Without the option an
#                     existing one is left as it is; while the file is there the unit loads it (a drop-in), otherwise no push is sent (480 as in A1).
#   - The binary (default gateway/bin/vox-gateway, from gateway/scripts/build.sh) goes to /opt/vox-gateway/vox-gateway.new, and its SHA-256
#     is compared on both sides. Then, on the engine, `vox-gateway.new -check` over the new settings and the real credentials: the gateway is
#     swapped only if its own checks pass (the settings and the new binary are left aside otherwise, and the running gateway is untouched).
#   - --when-idle (the default, waiting up to 10 minutes) waits for no call in /run/vox-gateway/status.json (calls.active and calls.setup 0,
#     the heartbeat fresh); --now does not wait (the restart still drains, §10.9). Then vox-gateway becomes vox-gateway.prev and .new the
#     binary (unless it is the same build: then .prev is kept, so a rollback target is never lost to a re-run), the unit
#     (gateway/vox-gateway.service) is put in place, the unit's start limit is cleared (`systemctl reset-failed`: it counts manual starts
#     too, so a gateway that kept failing to start would otherwise refuse this restart, a rollback's included), the gateway restarts, and
#     the run ends with `systemctl is-active` and a check that it listens on its two addresses only (§10.2). A failure names the binary
#     that is current and the one that is vox-gateway.prev.
#   - --rollback swaps vox-gateway.prev back the same way (after its own -check), with the settings as they are.
# A renewed certificate is read at the next start: systemd copies credentials when the unit starts, so run this again (--when-idle).
# On the live engine (CT 600) this is GATE A1a: Connor's go first (engine/live/vox-gateway-live.env, a real certificate).
set -euo pipefail
HERE=$PWD
cd "$(dirname "$0")"
REPO=$(cd .. && pwd)
abs() { case $1 in /*) printf '%s' "$1" ;; *) printf '%s/%s' "$HERE" "$1" ;; esac; }
usage() {
  echo "usage: gateway/install.sh <user@host> <ssh key> [--admin ip:port] [--public ip:port] [--env file] [--binary file] [--test-cert]" \
       "[--fcm-service-account file] [--when-idle[=10m]|--now]   or   <user@host> <ssh key> --rollback [--when-idle[=10m]|--now]" >&2
  exit 2
}
ADMIN='' PUBLIC='' ENVFILE='' BIN='' FCMFILE='' TESTCERT=0 WAIT='' ROLLBACK=0 ARGS=()
while [ $# -gt 0 ]; do
  case $1 in
    --admin|--public|--env|--binary|--fcm-service-account)
      [ $# -ge 2 ] || usage
      case $1 in --admin) ADMIN=$2 ;; --public) PUBLIC=$2 ;; --env) ENVFILE=$2 ;; --binary) BIN=$2 ;; --fcm-service-account) FCMFILE=$2 ;; esac
      shift ;;
    --admin=*) ADMIN=${1#*=} ;;
    --public=*) PUBLIC=${1#*=} ;;
    --fcm-service-account=*) FCMFILE=${1#*=} ;;
    --test-cert) TESTCERT=1 ;;
    --rollback) ROLLBACK=1 ;;
    --now|--when-idle|--when-idle=*)
      [ -z "$WAIT" ] || { echo "give --when-idle or --now once" >&2; exit 2; }
      WAIT=$1 ;;
    --*) echo "unknown option $1 (known: --admin, --public, --env, --binary, --test-cert, --fcm-service-account, --when-idle, --now, --rollback)" >&2; exit 2 ;;
    *) ARGS+=("$1") ;;
  esac
  shift
done
[ ${#ARGS[@]} = 2 ] || usage
DEST=${ARGS[0]} KEY=${ARGS[1]}
HOST=${DEST#*@}
[[ "$DEST" =~ ^[a-z_][a-z0-9_-]*@[A-Za-z0-9.-]+$ ]] || { echo "the destination must be user@host" >&2; exit 2; }
if [ "$ROLLBACK" = 1 ] && [ -n "$ADMIN$PUBLIC$ENVFILE$BIN$FCMFILE" ] || { [ "$ROLLBACK" = 1 ] && [ "$TESTCERT" = 1 ]; }; then
  echo "--rollback takes only --when-idle or --now: it puts the previous binary back with the settings as they are" >&2; exit 2
fi
# --when-idle[=<n>s|m|h], 10 minutes unless given; --now waits for nothing.
IDLE_S=600
case $WAIT in
  --now) IDLE_S=0 ;;
  --when-idle=*)
    w=${WAIT#*=}
    [[ "$w" =~ ^([0-9]{1,5})(s|m|h)$ ]] || { echo "--when-idle takes a time such as 90s, 10m or 1h" >&2; exit 2; }
    case ${BASH_REMATCH[2]} in s) IDLE_S=${BASH_REMATCH[1]} ;; m) IDLE_S=$((BASH_REMATCH[1] * 60)) ;; h) IDLE_S=$((BASH_REMATCH[1] * 3600)) ;; esac
    [ "$IDLE_S" -ge 1 ] && [ "$IDLE_S" -le 86400 ] || { echo "--when-idle waits from 1 s to 24 h" >&2; exit 2; } ;;
esac
# ip:port with a real IPv4 address (never a wildcard): $2 is "inside" (private or loopback, the admin API) or "device" (not loopback).
ipport() {
  [[ "$1" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3}):([0-9]{1,5})$ ]] || return 1
  local a=${BASH_REMATCH[1]} b=${BASH_REMATCH[2]} o
  for o in "${BASH_REMATCH[@]:1:4}"; do [ "$o" -le 255 ] || return 1; done
  [ "${BASH_REMATCH[5]}" -ge 1 ] && [ "${BASH_REMATCH[5]}" -le 65535 ] || return 1
  [ "${1%:*}" != 0.0.0.0 ] || return 1
  case $2 in
    inside) [ "$a" = 10 ] || [ "$a" = 127 ] || { [ "$a" = 172 ] && [ "$b" -ge 16 ] && [ "$b" -le 31 ]; } || { [ "$a" = 192 ] && [ "$b" = 168 ]; } ;;
    device) [ "$a" != 127 ] ;;
  esac
}
[ -z "$ADMIN" ] || ipport "$ADMIN" inside || { echo "--admin must be a private or loopback ip:port, never a wildcard or a public address (§10.2)" >&2; exit 2; }
[ -z "$PUBLIC" ] || ipport "$PUBLIC" device || { echo "--public must be the engine's ip:port, never a wildcard or loopback" >&2; exit 2; }
# Paths given are taken from where the script was run; the defaults are the repository's.
ENV_GIVEN=0
[ -z "$ENVFILE" ] || { ENVFILE=$(abs "$ENVFILE"); [ -f "$ENVFILE" ] || { echo "--env: no file $ENVFILE" >&2; exit 2; }; ENV_GIVEN=1; }
ENVFILE=${ENVFILE:-$REPO/engine/staging/vox-gateway.env}
BIN=$( [ -n "$BIN" ] && abs "$BIN" || echo "$REPO/gateway/bin/vox-gateway")
KEY=$(abs "$KEY")
# The push credential, checked before anything else is: one regular file of at most 16 KiB (the gateway's own -check reads it properly below).
if [ -n "$FCMFILE" ]; then
  FCMFILE=$(abs "$FCMFILE")
  [ -f "$FCMFILE" ] && [ -r "$FCMFILE" ] || { echo "--fcm-service-account: no readable file $FCMFILE (nothing on $HOST was changed)" >&2; exit 2; }
  [ "$(wc -c < "$FCMFILE")" -le 16384 ] || { echo "--fcm-service-account: $FCMFILE is larger than a service account key file (nothing was changed)" >&2; exit 2; }
fi
if [ "$ROLLBACK" = 0 ]; then
  [ -f "$BIN" ] && [ -x "$BIN" ] || { echo "no gateway binary at $BIN: build it first (gateway/scripts/build.sh)" >&2; exit 2; }
fi
CONF=~/.config/photonvox
GWLOCAL=$CONF/gateway-$HOST.secret AGLOCAL=$CONF/agent-gateway-$HOST.secret AGMAIN=$CONF/agent-$HOST.secret TURNLOCAL=$CONF/turn-$HOST.secret
PINLOCAL=$CONF/gateway-$HOST.pin
TS=$(date -u +%Y%m%dT%H%M%SZ)
on() { ssh -i "$KEY" -o ConnectTimeout=10 "$DEST" "$1"; }
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

# A secret file on this machine: made once and whole (under another name, then moved), then checked: one line of 32 or more letters, digits,
# '-' or '_' (64 hex digits as made here). A damaged file is never sent.
make_secret() {
  [ -f "$1" ] && return 0
  mkdir -p "$CONF" && chmod 700 "$CONF"
  (umask 077; python3 -c "import secrets; print(secrets.token_hex(32))" > "$1.new") && mv "$1.new" "$1"
}
good_secret() { [ "$(wc -l < "$1")" = 1 ] && grep -qE '^[0-9A-Za-z_-]{32,}$' "$1"; }
check_secret() {
  good_secret "$1" || { echo "$1: must hold one line of 32 or more letters, digits, '-' or '_'; fix or remove it (nothing on $HOST was changed)" >&2; exit 2; }
  chmod 600 "$1"
}

# 1. What the engine holds now (no secret is read; only whether each file is there).
STATE=$(on "bash -s" <<'REMOTE'
set -euo pipefail
d=/etc/vox-gateway/credentials
echo "env=$([ -f /etc/vox-gateway.env ] && echo yes || echo no)"
for f in secret turn-secret agent-secret previous-secret fcm-service-account tls.crt tls.key; do echo "cred_${f//[-.]/_}=$([ -s $d/$f ] && echo yes || echo no)"; done
echo "active=$(systemctl is-active vox-gateway 2>/dev/null || true)"
echo "current=$([ -x /opt/vox-gateway/vox-gateway ] && echo yes || echo no)"
echo "prev=$([ -x /opt/vox-gateway/vox-gateway.prev ] && echo yes || echo no)"
REMOTE
) || { echo "$HOST did not answer over ssh: nothing was changed" >&2; exit 1; }
st() { sed -n "s/^$1=//p" <<<"$STATE"; }

# wait_idle: the gateway is stopped, or its heartbeat (fresh) shows no call; up to IDLE_S seconds. 0 = do not wait.
wait_idle() {
  [ "$IDLE_S" != 0 ] || { echo "--now: not waiting for calls to end (the restart drains them, up to VOX_GATEWAY_DRAIN_MAX)"; return 0; }
  on "bash -s -- $IDLE_S" <<'REMOTE'
set -euo pipefail
LIMIT=$1 waited=0
busy() {
  [ "$(systemctl is-active vox-gateway 2>/dev/null || true)" = active ] || return 1
  python3 - /run/vox-gateway/status.json <<'PY'
import json, os, sys, time
try:
    st = os.stat(sys.argv[1])
    calls = json.load(open(sys.argv[1]))["calls"]
    n = int(calls["active"]) + int(calls["setup"])
except (OSError, ValueError, KeyError, TypeError):
    print("no readable heartbeat"); sys.exit(0)
if time.time() - st.st_mtime > 30:
    print("the heartbeat is older than 30 s"); sys.exit(0)
if n:
    print(f"{n} call(s) up"); sys.exit(0)
sys.exit(1)
PY
}
while why=$(busy); do
  [ "$waited" -lt "$LIMIT" ] || { echo "STOP: still busy after ${LIMIT}s ($why): nothing was swapped; run again later, or with --now" >&2; exit 1; }
  [ $((waited % 60)) != 0 ] || echo "waiting for the gateway to be idle ($why)"
  sleep 5; waited=$((waited + 5))
done
echo "the gateway is idle"
REMOTE
}

# restart_and_check <admin> <public> <install|rollback>: the unit in place, restarted, active, and listening on exactly its two addresses.
# The unit's start limit (five failed starts in 300 s) counts manual starts too, and only `systemctl reset-failed` lifts it before the
# interval ends (systemd.unit(5)): without it, after a gateway that kept failing to start, this restart would be refused as well, the
# rollback's included, with the binaries already swapped. So it is cleared first. On a failure it says which binary is current and which
# is vox-gateway.prev, so nobody runs the --rollback toggle again by mistake.
restart_and_check() {
  on "bash -s -- $1 $2 $3" <<'REMOTE'
set -euo pipefail
ADMIN=$1 PUBLIC=$2 WHY=$3
fail() {
  echo "FAIL  $1" >&2
  for b in vox-gateway vox-gateway.prev; do
    if [ -x /opt/vox-gateway/$b ]; then
      echo "      /opt/vox-gateway/$b is $(/opt/vox-gateway/$b -version 2>/dev/null || echo 'a binary that does not run'), sha256 $(sha256sum /opt/vox-gateway/$b | cut -d' ' -f1)" >&2
    else
      echo "      /opt/vox-gateway/$b: none" >&2
    fi
  done
  if [ "$WHY" = rollback ]; then
    echo "      the rollback's restart failed: do not run --rollback again (it would put back vox-gateway.prev, the binary just rolled back" \
         "from); read journalctl -u vox-gateway, then install a build that starts (gateway/install.sh … --binary <file>)" >&2
  else
    echo "      journalctl -u vox-gateway says why; gateway/install.sh … --rollback puts vox-gateway.prev back" >&2
  fi
  exit 1
}
systemctl daemon-reload
systemctl enable vox-gateway > /dev/null 2>&1
systemctl reset-failed vox-gateway > /dev/null 2>&1 || true
systemctl restart vox-gateway || echo "systemctl did not restart vox-gateway (above)" >&2
for _ in 1 2 3 4 5; do [ "$(systemctl is-active vox-gateway || true)" = active ] && break; sleep 1; done
[ "$(systemctl is-active vox-gateway || true)" = active ] || fail "vox-gateway is not active"
echo "ok    vox-gateway is active ($(/opt/vox-gateway/vox-gateway -version))"
for _ in 1 2 3 4 5; do
  socks=$(ss -H -lntup | awk '$1 == "tcp" && /"vox-gateway"/ { print $5 }' | sort -u | tr '\n' ' ')
  [ "$socks" = "$(printf '%s\n' "$ADMIN" "$PUBLIC" | sort -u | tr '\n' ' ')" ] && break
  sleep 1
done
[ "$socks" = "$(printf '%s\n' "$ADMIN" "$PUBLIC" | sort -u | tr '\n' ' ')" ] || fail "vox-gateway listens on '${socks% }', not exactly $ADMIN and $PUBLIC"
echo "ok    vox-gateway listens on $ADMIN (admin API) and $PUBLIC (devices) only"
REMOTE
}

setting() { sed -n "s/^$1=//p" "$2" | tail -n 1; }

if [ "$ROLLBACK" = 1 ]; then
  [ "$(st prev)" = yes ] || { echo "$HOST has no /opt/vox-gateway/vox-gateway.prev to roll back to: nothing was changed" >&2; exit 1; }
  on 'cat /etc/vox-gateway.env' > "$WORK/env"
  on "bash -s" <<'REMOTE'
set -euo pipefail
mapfile -t settings < <(grep -E '^[A-Z_][A-Z0-9_]*=' /etc/vox-gateway.env)
env -i "${settings[@]}" CREDENTIALS_DIRECTORY=/etc/vox-gateway/credentials STATE_DIRECTORY=/var/lib/vox-gateway RUNTIME_DIRECTORY=/run/vox-gateway \
  /opt/vox-gateway/vox-gateway.prev -check > /dev/null \
  || { echo "STOP: the previous binary refuses the settings or credentials (above): nothing was swapped" >&2; exit 1; }
echo "the previous binary passes -check: $(/opt/vox-gateway/vox-gateway.prev -version)"
REMOTE
  wait_idle
  on 'set -e; cd /opt/vox-gateway; mv vox-gateway vox-gateway.swap; mv vox-gateway.prev vox-gateway; mv vox-gateway.swap vox-gateway.prev'
  echo "rolled back on $HOST: the previous binary is current, and the one it replaced is vox-gateway.prev"
  restart_and_check "$(setting VOX_GATEWAY_ADMIN_LISTEN "$WORK/env")" "$(setting VOX_GATEWAY_PUBLIC_LISTEN "$WORK/env")" rollback
  exit 0
fi

# 2. The secrets on this machine, made once and checked before anything is sent.
make_secret "$GWLOCAL"; check_secret "$GWLOCAL"
make_secret "$AGLOCAL"; check_secret "$AGLOCAL"
if [ -f "$AGMAIN" ] && good_secret "$AGMAIN" && cmp -s "$AGLOCAL" "$AGMAIN"; then
  echo "$AGLOCAL equals the agent's main secret ($AGMAIN): the gateway may only ever hold its own; remove it (nothing on $HOST was changed)" >&2
  exit 2
fi
if [ "$(st cred_turn_secret)" = no ]; then
  [ -f "$TURNLOCAL" ] || { echo "$HOST has no TURN secret (/etc/vox-gateway/credentials/turn-secret) and this machine has no $TURNLOCAL:" \
    "install coturn first (engine/coturn/install.sh writes it); nothing was changed" >&2; exit 2; }
  check_secret "$TURNLOCAL"
fi
if [ "$(st cred_tls_crt)$(st cred_tls_key)" != yesyes ] && [ "$TESTCERT" = 0 ]; then
  echo "$HOST has no TLS pair in /etc/vox-gateway/credentials (tls.crt, tls.key): give --test-cert on staging, or put a real pair there;" \
       "nothing was changed" >&2; exit 2
fi

# 3. The settings: the engine's own on an update (only the lines named change), the --env file on a first install.
if [ "$(st env)" = yes ]; then
  [ "$ENV_GIVEN" = 0 ] || { echo "$HOST already has /etc/vox-gateway.env: an update keeps it, so --env is refused (change a listener with" \
    "--admin or --public, anything else by hand); nothing was changed" >&2; exit 2; }
  on 'cat /etc/vox-gateway.env' > "$WORK/env.old"
  MODE=update
else
  cp "$ENVFILE" "$WORK/env.old"
  MODE=install
fi
awk -v a="$ADMIN" -v p="$PUBLIC" -v first="$MODE" '
  (a != "" && /^VOX_GATEWAY_ADMIN_LISTEN=/) || (p != "" && /^VOX_GATEWAY_PUBLIC_LISTEN=/) || (p != "" && first == "install" && /^VOX_GATEWAY_PUBLIC_NAMES=/) { next }
  { print }
  END { if (a != "") print "VOX_GATEWAY_ADMIN_LISTEN=" a; if (p != "") print "VOX_GATEWAY_PUBLIC_LISTEN=" p
        if (p != "" && first == "install") print "VOX_GATEWAY_PUBLIC_NAMES=" p }' "$WORK/env.old" > "$WORK/env"
ADMIN_LISTEN=$(setting VOX_GATEWAY_ADMIN_LISTEN "$WORK/env") PUBLIC_LISTEN=$(setting VOX_GATEWAY_PUBLIC_LISTEN "$WORK/env")
ipport "$ADMIN_LISTEN" inside && ipport "$PUBLIC_LISTEN" device \
  || { echo "the settings must name the admin API's and the devices' ip:port (VOX_GATEWAY_ADMIN_LISTEN, VOX_GATEWAY_PUBLIC_LISTEN):" \
       "give --admin and --public; nothing was changed" >&2; exit 2; }
# The gateway's own rules, here: its -check over these settings, with stand-in credentials and a throwaway certificate.
mkdir -m 700 "$WORK/creds"
for f in secret turn-secret agent-secret; do (umask 077; python3 -c "import secrets; print(secrets.token_hex(32))" > "$WORK/creds/$f"); done
# The service account the engine will hold (the one given, or the one it has: only its presence matters to the settings): the gateway's own
# -check then reads the one given. Never printed.
[ -z "$FCMFILE" ] || (umask 077; cp "$FCMFILE" "$WORK/creds/fcm-service-account")
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 1 -subj /CN=check -keyout "$WORK/creds/tls.key" \
  -out "$WORK/creds/tls.crt" 2> /dev/null
mapfile -t SETTINGS < <(grep -E '^[A-Z_][A-Z0-9_]*=' "$WORK/env")
if ! env -i "${SETTINGS[@]}" CREDENTIALS_DIRECTORY="$WORK/creds" STATE_DIRECTORY=/var/lib/vox-gateway RUNTIME_DIRECTORY=/run/vox-gateway \
     "$BIN" -check > /dev/null 2> "$WORK/check.err"; then
  echo "the gateway refuses these settings (nothing on $HOST was changed):" >&2
  grep -v '^vox-gateway: the configuration is refused:$' "$WORK/check.err" | sed 's/^/  /' >&2
  exit 2
fi
if [ "$MODE" = update ]; then
  if cmp -s "$WORK/env.old" "$WORK/env"; then
    echo "updating: /etc/vox-gateway.env on $HOST is kept as it is"
  else
    echo "updating: /etc/vox-gateway.env on $HOST is kept${ADMIN:+, VOX_GATEWAY_ADMIN_LISTEN set to $ADMIN}${PUBLIC:+, VOX_GATEWAY_PUBLIC_LISTEN set to $PUBLIC}"
    grep -qxF "$(sed -n 's/^VOX_GATEWAY_PUBLIC_LISTEN=//p' "$WORK/env" | tail -n 1)" <(setting VOX_GATEWAY_PUBLIC_NAMES "$WORK/env" | tr ',' '\n') \
      || echo "note: VOX_GATEWAY_PUBLIC_NAMES does not name the new public listener: devices sign the name they dial (edit it by hand)"
  fi
else
  echo "first install on $HOST: settings from ${ENVFILE#$REPO/}${ADMIN:+, admin API on $ADMIN}${PUBLIC:+, devices on $PUBLIC}"
fi

# 4. The binary, compared on both sides, and the unit beside it.
WANT=$(sha256sum "$BIN" | cut -d' ' -f1)
on 'mkdir -p /opt/vox-gateway && chmod 755 /opt/vox-gateway && rm -f /opt/vox-gateway/vox-gateway.new /opt/vox-gateway/vox-gateway.service.new'
scp -q -i "$KEY" "$BIN" "$DEST:/opt/vox-gateway/vox-gateway.new"
scp -q -i "$KEY" vox-gateway.service "$DEST:/opt/vox-gateway/vox-gateway.service.new"
GOT=$(on 'chown root:root /opt/vox-gateway/vox-gateway.new && chmod 755 /opt/vox-gateway/vox-gateway.new && sha256sum /opt/vox-gateway/vox-gateway.new' | cut -d' ' -f1)
[ "$GOT" = "$WANT" ] || { echo "STOP: the binary's SHA-256 on $HOST ($GOT) is not this machine's ($WANT): the copy is left as vox-gateway.new and nothing was swapped" >&2; exit 1; }
echo "binary copied: sha256 $WANT on both sides ($(on '/opt/vox-gateway/vox-gateway.new -version'))"

# 5. Credentials: only those missing are written, from ssh's input (one line each: the gateway's, the agent's, the TURN secret or empty).
#    The engine compares the gateway's and the agent's with what it holds, by hash, and says only whether they differ.
{ head -n 1 "$GWLOCAL"; head -n 1 "$AGLOCAL"; if [ "$(st cred_turn_secret)" = no ]; then head -n 1 "$TURNLOCAL"; else echo; fi; } \
  | on "set -euo pipefail; umask 077; d=/etc/vox-gateway/credentials
    IFS= read -r gw; IFS= read -r ag; IFS= read -r tu
    mkdir -p \$d; chown root:root \$d; chmod 700 \$d
    put() { printf '%s\n' \"\$2\" > \$d/\$1.new; chmod 600 \$d/\$1.new; mv \$d/\$1.new \$d/\$1; echo \"credential \$1 written\"; }
    same() { [ \"\$(head -n 1 \$d/\$1 | sha256sum)\" = \"\$(printf '%s\n' \"\$2\" | sha256sum)\" ]; }
    if [ -s \$d/secret ]; then same secret \"\$gw\" && echo 'credential secret kept (the same as this machine'\"'\"'s)' \
      || echo 'credential secret kept: it DIFFERS from gateway-<host>.secret on this machine, so vox-api must be given the engine'\"'\"'s (set-gateway)'
    else put secret \"\$gw\"; fi
    if [ -s \$d/agent-secret ]; then same agent-secret \"\$ag\" && echo 'credential agent-secret kept (the same as this machine'\"'\"'s)' \
      || echo 'credential agent-secret kept: it DIFFERS from agent-gateway-<host>.secret on this machine (agent/install.sh --gateway gives the agent that one)'
    else put agent-secret \"\$ag\"; fi
    if [ -s \$d/turn-secret ]; then echo 'credential turn-secret kept (coturn'\"'\"'s)'
    elif [ -n \"\$tu\" ]; then put turn-secret \"\$tu\"
    else echo 'STOP: no turn-secret on the engine or this machine' >&2; exit 1; fi"
# The push credential, when one is given: base64 on one line (with its newline: `read` returns 1 at an end of input with none, and set -e would stop the engine's side) through ssh's input, so its content is on no command line and in no output. The same
# file is kept; a different one replaces it, the old kept beside it (0600).
if [ -n "$FCMFILE" ]; then
  { base64 -w0 "$FCMFILE"; echo; } | on "set -euo pipefail; umask 077; d=/etc/vox-gateway/credentials
    IFS= read -r b64
    mkdir -p \$d; chown root:root \$d; chmod 700 \$d
    printf '%s' \"\$b64\" | base64 -d > \$d/fcm-service-account.new
    if [ -s \$d/fcm-service-account ] && cmp -s \$d/fcm-service-account \$d/fcm-service-account.new; then
      rm \$d/fcm-service-account.new; echo 'credential fcm-service-account kept (the same as the file given)'
    else
      if [ -s \$d/fcm-service-account ]; then cp -p \$d/fcm-service-account \$d/fcm-service-account.old-$TS; echo 'credential fcm-service-account replaced (the old one kept as fcm-service-account.old-$TS)'
      else echo 'credential fcm-service-account written'; fi
      chmod 600 \$d/fcm-service-account.new; mv \$d/fcm-service-account.new \$d/fcm-service-account
    fi"
fi
on "bash -s -- ${PUBLIC_LISTEN%:*} $TESTCERT" <<'REMOTE'
set -euo pipefail
IP=$1 TESTCERT=$2 d=/etc/vox-gateway/credentials
if [ ! -s $d/tls.crt ] || [ ! -s $d/tls.key ]; then
  [ "$TESTCERT" = 1 ] || { echo "STOP: no TLS pair in $d" >&2; exit 1; }
  (umask 077; openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 825 -subj "/CN=$IP" \
     -addext "subjectAltName=IP:$IP" -addext "extendedKeyUsage=serverAuth" -keyout $d/tls.key.new -out $d/tls.crt.new 2> /dev/null)
  mv $d/tls.key.new $d/tls.key; mv $d/tls.crt.new $d/tls.crt
  echo "self-signed certificate for $IP made in $d (staging only; the key stays on the engine)"
fi
chmod 600 $d/tls.key $d/tls.crt
# A rotation's previous secret is loaded only while it is there: a LoadCredential= line naming a missing file stops the unit.
dropin=/etc/systemd/system/vox-gateway.service.d
if [ -s $d/previous-secret ]; then
  mkdir -p $dropin; chmod 600 $d/previous-secret
  printf '[Service]\nLoadCredential=previous-secret:%s/previous-secret\n' $d > $dropin/previous-secret.conf
  echo "credential previous-secret is there: loaded too (a rotation; remove it, then run this again, when vox-api has the new secret)"
else
  rm -f $dropin/previous-secret.conf
fi
# The push credential likewise (A3): loaded only while the file is there, so a gateway with no push credential starts as it always did.
if [ -s $d/fcm-service-account ]; then
  mkdir -p $dropin; chmod 600 $d/fcm-service-account
  printf '[Service]\nLoadCredential=fcm-service-account:%s/fcm-service-account\n' $d > $dropin/fcm-service-account.conf
  echo "credential fcm-service-account is there: loaded (the gateway wakes closed Android apps for calls)"
else
  rm -f $dropin/fcm-service-account.conf
fi
rmdir $dropin 2> /dev/null || true
REMOTE
PIN=$(on "openssl x509 -in /etc/vox-gateway/credentials/tls.crt -pubkey -noout | openssl pkey -pubin -outform der | openssl dgst -sha256 -binary | openssl base64 -A")
[[ "$PIN" =~ ^[A-Za-z0-9+/]{43}=$ ]] || { echo "STOP: the certificate's SPKI pin could not be read on $HOST" >&2; exit 1; }
(umask 022; mkdir -p "$CONF"; printf '%s\n' "$PIN" > "$PINLOCAL")
echo "certificate SPKI pin (public; kept in $PINLOCAL for engine/staging/a1/device.mjs): $PIN"

# 6. The new binary's own checks over the new settings and the real credentials, before anything is swapped.
on 'umask 022; cat > /opt/vox-gateway/vox-gateway.env.new' < "$WORK/env"
on "bash -s" <<'REMOTE'
set -euo pipefail
mapfile -t settings < <(grep -E '^[A-Z_][A-Z0-9_]*=' /opt/vox-gateway/vox-gateway.env.new)
if ! env -i "${settings[@]}" CREDENTIALS_DIRECTORY=/etc/vox-gateway/credentials STATE_DIRECTORY=/var/lib/vox-gateway \
     RUNTIME_DIRECTORY=/run/vox-gateway /opt/vox-gateway/vox-gateway.new -check; then
  rm -f /opt/vox-gateway/vox-gateway.env.new
  echo "STOP: vox-gateway.new -check refused the settings or the credentials (above): nothing was swapped; the gateway runs as before" >&2
  exit 1
fi
REMOTE

# 7. When idle (or --now): settings, binary and unit swapped, the gateway restarted and checked. The same build as the one running (a
#    renewed certificate, a listener moved) is not swapped: vox-gateway.prev stays the build before, so --rollback still has one.
wait_idle
SWAP=$(on "set -e; cd /opt/vox-gateway
  if [ -f /etc/vox-gateway.env ] && ! cmp -s /etc/vox-gateway.env vox-gateway.env.new; then cp -p /etc/vox-gateway.env /etc/vox-gateway.env.bak-a1-$TS; fi
  chmod 644 vox-gateway.env.new; mv vox-gateway.env.new /etc/vox-gateway.env
  if [ -f vox-gateway ] && cmp -s vox-gateway vox-gateway.new; then
    rm vox-gateway.new; echo same
  else
    if [ -f vox-gateway ]; then mv vox-gateway vox-gateway.prev; fi
    mv vox-gateway.new vox-gateway; echo swapped
  fi
  chmod 644 vox-gateway.service.new; mv vox-gateway.service.new /etc/systemd/system/vox-gateway.service")
if [ "$SWAP" = same ]; then
  echo "the same build as the one running (sha256 $WANT): not swapped, so vox-gateway.prev is kept as it was" \
       "($( [ "$(st prev)" = yes ] && echo 'the build before, for --rollback' || echo 'none yet')); the settings and the unit are in place"
else
  echo "swapped on $HOST: $( [ "$(st current)" = yes ] && echo 'the binary before is vox-gateway.prev (--rollback)' || echo 'first binary installed')"
fi
restart_and_check "$ADMIN_LISTEN" "$PUBLIC_LISTEN" install
[ "$MODE" = update ] || echo "next: the agent's side of agent-secret (agent/install.sh $DEST $KEY --gateway), then vox-api's: manage set-gateway" \
  "(scripts/dev-stack.sh seed-a1 on staging) with $GWLOCAL on its input"
