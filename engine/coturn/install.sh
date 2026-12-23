#!/usr/bin/env bash
# coturn on an engine (docs/A1-PLAN.md §12.3), run by the lead from the runner:
#   engine/coturn/install.sh <user@host> <ssh key> <listen ip> <media ip> [--test-cert] [--external-ip <public ip>]
#   engine/coturn/install.sh --print-config <listen ip> <media ip> [--external-ip <public ip>]
#                                                                           the configuration it would write (no secret), for review
#   e.g. engine/coturn/install.sh root@10.10.0.60 ~/.ssh/vox_staging 10.10.0.60 10.10.0.60 --test-cert      (staging, L1)
# --external-ip is for an engine behind NAT (CT 600: FreeSWITCH's autonat, docs/DEPLOY.md "Proposed for GATE A1a"; P12, 2026-12-12). There
# FreeSWITCH's SDP names its public address (ext-rtp-ip) and its candidate ACL is wan.auto, so (1) coturn must report its relayed address
# as the public one (external-ip=<public>/<listen>), or FreeSWITCH refuses the relay candidate, and (2) the peer a device asks coturn to
# reach is the public address, which is allowed beside <media ip>. A packet from coturn to the engine's own public address must never
# leave the host (the colo router would hairpin it back past the relay drop line, to any port it forwards), so the installer then also
# requires two nat OUTPUT lines, live and in rules.v4, commented photonvox-a1-turn-local, that deliver to <media ip> on the host itself
# the UDP for the public address from coturn's relay ports (any destination port) and from FreeSWITCH's RTP range to the relay ports:
#   -A OUTPUT -d <public>/32 -p udp -m udp --sport 49152:49407 -m comment --comment photonvox-a1-turn-local -j DNAT --to-destination <media ip>
#   -A OUTPUT -d <public>/32 -p udp -m udp --sport <rtp range> --dport 49152:49407 -m comment --comment photonvox-a1-turn-local -j DNAT --to-destination <media ip>
# (engine/live/a1-firewall.sh apply <public ip> writes them on CT 600, and refuses to take them away while this configuration names the
# address). The relay drop line then sees those packets over lo; nothing else the host sends to its public address is touched.
# UNPROVEN on staging (no NAT there): GATE A1a proves it with relay-only calls on CT 600 before anyone but the proof's devices enrolls.
# What it does on the engine:
#   - checks first (nothing changed if one fails): 3478 and 5349 free or already coturn's; the relay range clear of FreeSWITCH's RTP range
#     (switch.conf.xml, 16384-32768 when unset); and the relay drop line live and in /etc/iptables/rules.v4, ahead of `-i lo -j ACCEPT`:
#     UDP over lo to <media ip> from the relay ports, to any port outside the RTP range, is dropped (comment photonvox-a1-turn-relay;
#     engine/staging/a1-firewall.sh writes it on staging). coturn checks a peer's address, never its port, so without that line anyone
#     holding TURN credentials could reach every UDP port on <media ip> (snmpd, SIP) from the engine's own address, past the firewall;
#   - `apt-get install --no-install-recommends coturn` with the package's own start held back (policy-rc.d), so the stock configuration,
#     which relays for anyone, never runs; then `apt-mark hold coturn`;
#   - /etc/turnserver.conf from engine/coturn/turnserver.conf.tmpl (root:turnserver 0640; the one before kept as .bak-a1-<ts>): use-auth-secret,
#     listening and relay on <listen ip>, every peer refused but <media ip> (FreeSWITCH's media address), so coturn is never a relay into
#     the colo LAN;
#   - with --test-cert, a self-signed P-256 certificate for <listen ip> when there is none (/etc/coturn/tls); without it one must be there;
#   - the shared secret: made once on this machine in ~/.config/photonvox/turn-<host>.secret (0600), sent on ssh's input only, written into
#     the configuration and as vox-gateway's credential /etc/vox-gateway/credentials/turn-secret (root 0600; gateway/install.sh keeps it).
#     It is never printed and never on a command line;
#   - /etc/systemd/system/coturn.service.d/photonvox.conf: at most 256 MB of memory, so a flaw in coturn can never take the memory that calls
#     need (it shares this host with FreeSWITCH); systemd starts it again when it goes over;
#   - restart, enable, then checks that coturn is active, listens on <listen ip> only, and has no DTLS listener (CVE-2026-73214).
# Debian 12's coturn (4.6.1) gets no more fixes: engine/coturn/build.sh builds the pinned newer one, and docs/ENGINE-UPGRADE.md has the change.
# On the live engine (CT 600) this is GATE A1a: Connor's go first, and a real certificate.
set -euo pipefail
cd "$(dirname "$0")"
MIN_PORT=49152 MAX_PORT=49407
ipv4() { [[ "$1" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]] && for o in "${BASH_REMATCH[@]:1}"; do [ "$o" -le 255 ] || return 1; done; }
render() {   # render <host> <listen ip> <media ip> <rtp range> [<external ip>]: the configuration without its secret line
  local ext=() peer=()
  if [ -n "${5:-}" ]; then
    ext=(-e "s#^relay-ip=.*#&\\n\\n\\# Behind NAT: the relayed address is reported as the public one (FreeSWITCH's candidate ACL is wan.auto)\\nexternal-ip=$5/$2#")
    peer=(-e "s#^allowed-peer-ip=.*#&\\n\\# FreeSWITCH's public address, as its SDP names it (delivered on this host by the photonvox-a1-turn-local nat lines)\\nallowed-peer-ip=$5#")
  fi
  sed -e "s/{{HOST}}/$1/g" -e "s/{{LISTEN_IP}}/$2/g" -e "s/{{MEDIA_IP}}/$3/g" -e "s/{{RTP_RANGE}}/$4/g" \
      -e "s/{{MIN_PORT}}/$MIN_PORT/g" -e "s/{{MAX_PORT}}/$MAX_PORT/g" -e "s/{{REALM}}/photonvox/g" "${ext[@]}" "${peer[@]}" turnserver.conf.tmpl
}
# --external-ip <ip> (or --external-ip=<ip>): a public IPv4 address, never private, loopback, a wildcard or the listen address.
public_ipv4() {
  ipv4 "$1" && [[ ! "$1" =~ ^(0|10|127)\. ]] && [[ ! "$1" =~ ^192\.168\. ]] && [[ ! "$1" =~ ^172\.(1[6-9]|2[0-9]|3[01])\. ]] \
    && [[ ! "$1" =~ ^100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\. ]] && [[ ! "$1" =~ ^169\.254\. ]]
}
TESTCERT=0 EXT='' ARGS=()
while [ $# -gt 0 ]; do
  case $1 in
    --test-cert) TESTCERT=1 ;;
    --external-ip) [ $# -ge 2 ] || { echo "--external-ip takes the engine's public IPv4 address" >&2; exit 2; }; EXT=$2; shift ;;
    --external-ip=*) EXT=${1#*=} ;;
    --print-config) ARGS+=("$1") ;;
    --*) echo "unknown option $1 (known: --test-cert, --external-ip, --print-config)" >&2; exit 2 ;;
    *) ARGS+=("$1") ;;
  esac
  shift
done
[ -z "$EXT" ] || public_ipv4 "$EXT" || { echo "--external-ip must be the engine's public IPv4 address (not private, loopback or a wildcard)" >&2; exit 2; }
if [ "${ARGS[0]:-}" = --print-config ]; then
  [ ${#ARGS[@]} = 3 ] && ipv4 "${ARGS[1]}" && ipv4 "${ARGS[2]}" \
    || { echo "usage: install.sh --print-config <listen ip> <media ip> [--external-ip <public ip>]" >&2; exit 2; }
  render "<host>" "${ARGS[1]}" "${ARGS[2]}" "16384-32768" "$EXT"
  exit 0
fi
[ "$TESTCERT" = 0 ] || [ -z "$EXT" ] || { echo "--test-cert is for staging; an engine behind NAT (--external-ip) takes a real certificate" >&2; exit 2; }
set -- "${ARGS[@]}"
[ $# = 4 ] || { echo "usage: engine/coturn/install.sh <user@host> <ssh key> <listen ip> <media ip> [--test-cert] [--external-ip <public ip>]" >&2; exit 2; }
DEST=$1 KEY=$2 LISTEN=$3 MEDIA=$4
HOST=${DEST#*@}
[[ "$DEST" =~ ^[a-z_][a-z0-9_-]*@[A-Za-z0-9.-]+$ ]] || { echo "the destination must be user@host" >&2; exit 2; }
ipv4 "$LISTEN" && ipv4 "$MEDIA" || { echo "the listen and media addresses must be IPv4 addresses" >&2; exit 2; }
[ "$LISTEN" != 0.0.0.0 ] && [ "${LISTEN%%.*}" != 127 ] || { echo "coturn listens on the engine's own address, never a wildcard or loopback" >&2; exit 2; }
[ "$MEDIA" != 0.0.0.0 ] && [ "${MEDIA%%.*}" != 127 ] || { echo "the media address is FreeSWITCH's (rtp-ip), never a wildcard or loopback" >&2; exit 2; }
on() { ssh -i "$KEY" -o ConnectTimeout=10 "$DEST" "$1"; }
LOCAL=~/.config/photonvox/turn-$HOST.secret
TS=$(date -u +%Y%m%dT%H%M%SZ)

# The secret, made once and whole (written under another name and moved), then checked: one line of 32 or more letters, digits, '-' or '_'
# (vox-gateway refuses a shorter one; anything else is a damaged file, which is never sent).
if [ ! -f "$LOCAL" ]; then
  mkdir -p ~/.config/photonvox && chmod 700 ~/.config/photonvox
  (umask 077; python3 -c "import secrets; print(secrets.token_hex(32))" > "$LOCAL.new") && mv "$LOCAL.new" "$LOCAL"
fi
[ "$(wc -l < "$LOCAL")" = 1 ] && grep -qE '^[0-9A-Za-z_-]{32,}$' "$LOCAL" \
  || { echo "$LOCAL: must hold one line of 32 or more letters, digits, '-' or '_'; fix or remove it (nothing on $HOST was changed)" >&2; exit 2; }
chmod 600 "$LOCAL"

# 1. Checks, then the package (its own start held back).
RTP=$(on "bash -s -- $MIN_PORT $MAX_PORT $MEDIA ${EXT:-none}" <<'REMOTE'
set -euo pipefail
MIN=$1 MAX=$2 MEDIA=$3 EXT=$4
f=/etc/freeswitch/autoload_configs/switch.conf.xml
get() { [ -f $f ] && sed -n "s/^[[:space:]]*<param name=\"$1\" value=\"\([0-9]*\)\".*/\1/p" $f | tail -n 1 || true; }
start=$(get rtp-start-port); end=$(get rtp-end-port); start=${start:-16384}; end=${end:-32768}
[ "$MAX" -lt "$start" ] || [ "$MIN" -gt "$end" ] || { echo "STOP: the relay range $MIN-$MAX overlaps FreeSWITCH's RTP range $start-$end; nothing changed" >&2; exit 1; }
relay="-A INPUT -d $MEDIA/32 -i lo -p udp -m udp --sport $MIN:$MAX ! --dport $start:$end -m comment --comment photonvox-a1-turn-relay -j DROP"
n=$(iptables -S INPUT | grep -nxF -- "$relay" | head -n 1 | cut -d: -f1 || true)
lo=$(iptables -S INPUT | grep -nxF -- '-A INPUT -i lo -j ACCEPT' | head -n 1 | cut -d: -f1 || true)
{ [ -n "$n" ] && { [ -z "$lo" ] || [ "$n" -lt "$lo" ]; } && grep -qxF -- "$relay" /etc/iptables/rules.v4 2> /dev/null; } || {
  echo "STOP: no INPUT line, live and in /etc/iptables/rules.v4 ahead of '-A INPUT -i lo -j ACCEPT', drops UDP from the relay ports" \
    "$MIN-$MAX to $MEDIA outside FreeSWITCH's RTP range $start-$end. Without it a TURN client reaches every UDP port on $MEDIA." \
    "On staging: engine/staging/a1-firewall.sh apply. Nothing changed" >&2; exit 1; }
if [ "$EXT" != none ]; then
  for local_line in "-A OUTPUT -d $EXT/32 -p udp -m udp --sport $MIN:$MAX -m comment --comment photonvox-a1-turn-local -j DNAT --to-destination $MEDIA" \
      "-A OUTPUT -d $EXT/32 -p udp -m udp --sport $start:$end --dport $MIN:$MAX -m comment --comment photonvox-a1-turn-local -j DNAT --to-destination $MEDIA"; do
    { iptables -t nat -S OUTPUT | grep -qxF -- "$local_line" && grep -qxF -- "$local_line" /etc/iptables/rules.v4 2> /dev/null; } || {
      echo "STOP: the nat OUTPUT lines (comment photonvox-a1-turn-local) that deliver coturn's and FreeSWITCH's UDP for the public address" \
        "$EXT to $MEDIA on this host are not both live and in /etc/iptables/rules.v4 (missing: ${local_line#-A OUTPUT }). Without them" \
        "coturn's packets to $EXT leave the host and come back past the relay drop line. On CT 600: engine/live/a1-firewall.sh apply $EXT." \
        "Nothing changed" >&2; exit 1; }
  done
fi
others=$(ss -H -lntup | awk '$5 ~ /:(3478|5349)$/ && $0 !~ /"turnserver"/' || true)
[ -z "$others" ] || { echo "STOP: something else listens on 3478 or 5349; nothing changed:" >&2; echo "$others" >&2; exit 1; }
if ! dpkg-query -W -f='${Status}' coturn 2>/dev/null | grep -E '^(install|hold) ok installed$' > /dev/null; then      # `hold`: this script holds it below
  [ ! -e /usr/sbin/policy-rc.d ] || { echo "STOP: /usr/sbin/policy-rc.d is there already: install coturn by hand; nothing changed" >&2; exit 1; }
  trap 'rm -f /usr/sbin/policy-rc.d' EXIT
  printf '#!/bin/sh\n# PhotonVox engine/coturn/install.sh: no service starts while coturn is installed\nexit 101\n' > /usr/sbin/policy-rc.d
  chmod 755 /usr/sbin/policy-rc.d
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends -o Dpkg::Options::=--force-confold coturn > /dev/null
  rm -f /usr/sbin/policy-rc.d; trap - EXIT
  # Enabled by the package, so a reboot before the configuration below would run the stock one: off until step 3 enables it.
  systemctl disable coturn > /dev/null 2>&1 || true
  echo "coturn installed (not started, and not enabled, with the stock configuration)" >&2
fi
apt-mark hold coturn > /dev/null
echo "$start-$end"
REMOTE
)

# 2. The configuration and the gateway's credential: the secret is the first line of ssh's input, the configuration the rest.
{ head -n 1 "$LOCAL"; render "$HOST" "$LISTEN" "$MEDIA" "$RTP" "$EXT"; } | on "set -euo pipefail; umask 027; IFS= read -r s
  f=/etc/turnserver.conf
  { cat; printf 'static-auth-secret=%s\n' \"\$s\"; } > \$f.new
  chown root:turnserver \$f.new; chmod 0640 \$f.new
  [ ! -f \$f ] || cp -p \$f \$f.bak-a1-$TS
  mv \$f.new \$f
  umask 077; mkdir -p /etc/vox-gateway/credentials; chmod 700 /etc/vox-gateway/credentials
  printf '%s\n' \"\$s\" > /etc/vox-gateway/credentials/turn-secret.new; chmod 600 /etc/vox-gateway/credentials/turn-secret.new
  mv /etc/vox-gateway/credentials/turn-secret.new /etc/vox-gateway/credentials/turn-secret"
echo "$HOST: /etc/turnserver.conf written (relay $MIN_PORT-$MAX_PORT, peers: $MEDIA${EXT:+ and $EXT (external-ip $EXT/$LISTEN)} only; RTP is $RTP)," \
  "and vox-gateway's turn-secret, from $LOCAL"

# 3. The certificate, the restart, the checks.
on "bash -s -- $LISTEN $TESTCERT" <<'REMOTE'
set -euo pipefail
LISTEN=$1 TESTCERT=$2
d=/etc/coturn/tls
mkdir -p $d
if [ "$TESTCERT" = 1 ] && [ ! -s $d/turn.crt ]; then
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 825 -subj "/CN=$LISTEN" \
    -addext "subjectAltName=IP:$LISTEN" -keyout $d/turn.key -out $d/turn.crt 2> /dev/null
  echo "self-signed certificate for $LISTEN made in $d (staging only)"
fi
[ -s $d/turn.crt ] && [ -s $d/turn.key ] || { echo "STOP: no certificate in $d (give --test-cert on staging; a real one elsewhere); coturn not restarted" >&2; exit 1; }
chown root:turnserver $d/turn.key; chmod 640 $d/turn.key; chmod 644 $d/turn.crt
u=/etc/systemd/system/coturn.service.d
mkdir -p $u
printf '# PhotonVox engine/coturn/install.sh: coturn never takes the memory that calls need\n[Service]\nMemoryMax=256M\nRestart=on-failure\nRestartSec=5\n' > $u/photonvox.conf
systemctl daemon-reload
systemctl enable coturn > /dev/null 2>&1
systemctl restart coturn
sleep 1
[ "$(systemctl is-active coturn)" = active ] || { echo "FAIL  coturn is not active (journalctl -u coturn)" >&2; exit 1; }
echo "ok    coturn is active"
socks=$(ss -H -lntup | awk '/"turnserver"/ { print $1 " " $5 }')
[ -n "$socks" ] || { echo "FAIL  coturn listens on nothing" >&2; exit 1; }
off=$(awk -v ip="$LISTEN" '{ a = $2; sub(/:[0-9]+$/, "", a); if (a != ip) print }' <<<"$socks")
[ -z "$off" ] || { echo "FAIL  coturn listens off $LISTEN: $off" >&2; exit 1; }
echo "ok    coturn listens on $LISTEN only ($(awk '{ p = $2; sub(/.*:/, "", p); print $1 "/" p }' <<<"$socks" | sort -u | tr '\n' ' '))"
! grep -q '^udp .*:5349$' <<<"$socks" && grep -q '^no-dtls$' /etc/turnserver.conf && echo "ok    no DTLS listener" \
  || { echo "FAIL  coturn takes DTLS (UDP 5349, or no no-dtls line): CVE-2026-73214" >&2; exit 1; }
grep -q '^use-auth-secret$' /etc/turnserver.conf && echo "ok    use-auth-secret" || { echo "FAIL  no use-auth-secret" >&2; exit 1; }
REMOTE

# 4. With --test-cert, the certificate's SPKI pin (public, not a secret) for the headless devices, which trust staging's self-signed
#    certificates by pin only (engine/staging/a1/device.mjs reads turn-<host>.pin beside gateway-<host>.pin; L2 #11, TURN over TLS).
if [ "$TESTCERT" = 1 ]; then
  pin=$(on "cat /etc/coturn/tls/turn.crt" | openssl x509 -pubkey -noout | openssl pkey -pubin -outform der | openssl dgst -sha256 -binary | base64)
  (umask 077; printf '%s\n' "$pin" > ~/.config/photonvox/turn-$HOST.pin)
  echo "certificate SPKI pin (public; kept in ~/.config/photonvox/turn-$HOST.pin for engine/staging/a1/device.mjs): $pin"
fi
