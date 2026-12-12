#!/usr/bin/env bash
# Staging never reaches a carrier (Connor, 2026-11-13; BUILD-GUIDE Step 0.6). Run from the runner; read-only apart from two test packets that
# the staging guard drops on the way out. Fails if:
#   - Connor's guard (nftables table inet vox_guard) is missing a rule;
#   - FusionPBX or FreeSWITCH has any gateway that does not point at LXC 800 (10.10.0.80, where only SIPp answers: the upstream stand-in, also
#     for the takeover rehearsal's copy, whose gateway keeps the live one's id);
#   - a SIP INVITE from FreeSWITCH to a public address, or a packet to the HTC trunk's network, is not dropped by the guard.
set -euo pipefail
STAGING="${STAGING:-root@10.10.0.60}"
KEY="${KEY:-$HOME/.ssh/vox_staging}"
on() { ssh -i "$KEY" -o ConnectTimeout=10 "$STAGING" "$@"; }
fail=0
ok()  { echo "ok    $*"; }
bad() { echo "FAIL  $*"; fail=1; }

guard="$(on 'nft list table inet vox_guard' 2>/dev/null || true)"
for c in "HTC trunk: never from staging" "no SIP to public addresses" "no SIP over IPv6 to public addresses"; do
  grep -qF "\"$c\"" <<<"$guard" && ok "guard rule: $c" || bad "guard rule missing: $c"
done

# Gateways, in FusionPBX's table and in FreeSWITCH itself (which names them by FusionPBX's gateway uuid). Only ones pointing at the SIPp stand-in on
# LXC 800 are allowed, whatever their name: where a gateway sends calls is what keeps staging away from every carrier.
db="$(on "sudo -u postgres psql -d fusionpbx -qtAX -F'|' -c \"select gateway_uuid, gateway, proxy from v_gateways\"")"
allowed="$(awk -F'|' '$3 ~ /^10\.10\.0\.80(:[0-9]+)?$/ { print $1 }' <<<"$db")"
others="$(awk -F'|' 'NF && $3 !~ /^10\.10\.0\.80(:[0-9]+)?$/ { print $2 " (" $3 ")" }' <<<"$db")"
[ -z "$others" ] && ok "FusionPBX gateways: $(grep -c . <<<"$db" || true), all to the SIPp stand-in on LXC 800" || bad "FusionPBX has a gateway other than the SIPp upstream: $(paste -sd, - <<<"$others")"
fsgw="$(on "fs_cli -x 'sofia status gateway'" | awk 'NF >= 2 && $1 ~ /::/ && $1 != "Profile::Gateway-Name" { sub(/^[^:]*::/, "", $1); print $1 }' \
        | grep -vxF -f <(printf '%s\n' $allowed none-allowed) || true)"
[ -z "$fsgw" ] && ok "FreeSWITCH gateways: none but those to the SIPp stand-in" || bad "FreeSWITCH has gateways that are not the SIPp upstream: $(paste -sd, - <<<"$fsgw")"

# The blocked INVITE. 198.51.100.10 is a documentation address (RFC 5737): public as far as the guard is concerned, routed nowhere.
count() { on "nft list table inet vox_guard" | grep -F "\"$1\"" | grep -oE 'packets [0-9]+' | awk '{print $2}'; }
before="$(count 'no SIP to public addresses')"
on "fs_cli -x 'originate {originate_timeout=3,ignore_early_media=true}sofia/external/staging-check@198.51.100.10:5060 &park()'" > /dev/null 2>&1 || true
after="$(count 'no SIP to public addresses')"
[ "$after" -gt "$before" ] && ok "INVITE to a public address dropped by the guard ($((after - before)) packets)" || bad "INVITE to a public address was not dropped by the guard"

before="$(count 'HTC trunk: never from staging')"
on "timeout 2 bash -c 'echo > /dev/udp/172.30.254.1/5060' 2>/dev/null; true"
after="$(count 'HTC trunk: never from staging')"
[ "$after" -gt "$before" ] && ok "packet to the HTC trunk's network dropped by the guard" || bad "packet to the HTC trunk's network was not dropped"

# ---- A1 (docs/A1-PLAN.md §12.6): what the app's calling adds must not open anything. Each check passes when its piece is not installed.
HOST="${STAGING#*@}"
MEDIA_IP="${MEDIA_IP:-$HOST}"      # the engine's own address: FreeSWITCH's media (coturn's only allowed peer) and where coturn listens
q() { on "sudo -u postgres psql -d fusionpbx -qtAX -c \"$1\""; }
fsstatus="$(on "fs_cli -x 'sofia status'")"
socks="$(on 'ss -H -lntup')"

# No new SIP: FusionPBX's four profiles and `apps`, nothing else; FreeSWITCH listens off loopback only on internal's 5060, external's 5080
# and spike 2a's WSS 7443 (listed for removal at the next restart window: engine/staging/webrtc.sh restore-spike).
profiles="$(awk 'NF >= 4 && $2 == "profile" { print $1 }' <<<"$fsstatus" | sort -u)"
unknown="$(grep -vxE 'internal|external|internal-ipv6|external-ipv6|apps' <<<"$profiles" || true)"
[ -z "$unknown" ] && ok "SIP profiles: $(paste -sd, - <<<"$profiles") (no new one)" || bad "a new SIP profile is running: $(paste -sd, - <<<"$unknown")"
pub="$(awk '/"freeswitch"/ { a = $5; p = a; sub(/.*:/, "", p); sub(/:[0-9]+$/, "", a); gsub(/[][]/, "", a); sub(/%.*/, "", a)
            if (((p >= 5060 && p <= 5099) || p == 5066 || p == 7443) && a != "127.0.0.1" && a != "::1") print p }' <<<"$socks" | sort -un)"
extra="$(grep -vxE '5060|5080|7443' <<<"$pub" || true)"
[ -z "$extra" ] && ok "public SIP ports: $(paste -sd, - <<<"$pub") only" || bad "FreeSWITCH listens for SIP off loopback on a new port: $(paste -sd, - <<<"$extra")"

# The apps profile: SIP and WS on 127.0.0.1 only, no WSS or TLS (the same checks as engine/staging/apps-profile.sh verify).
if grep -qE '^[[:space:]]*apps[[:space:]]+profile[[:space:]]' <<<"$fsstatus"; then
  while IFS= read -r l; do
    case $l in "ok    "*) ok "apps: ${l#ok    }" ;; "FAIL  "*) bad "apps: ${l#FAIL  }" ;; esac
  done < <({ echo "== sofia status"; echo "$fsstatus"; echo "== sofia status profile apps"; on "fs_cli -x 'sofia status profile apps'"
             echo "== ss"; echo "$socks"; } | python3 "$(dirname "$0")/../engine/apps_profile.py" verify-fs || true)
else
  ok "apps profile: not running (nothing to check)"
fi

# The event guard (SPIKES §2e): 127.0.0.1 is never blocked, it is allowed by photonvox-local whenever the apps rows exist, and no profile
# applies that list (an applied list would let localhost skip digest).
blocked="$(on 'iptables -S sip-auth-fail 2>/dev/null; iptables -S sip-auth-ip 2>/dev/null; true' | grep -E -- '-s 127\.0\.0\.1(/32)? ' || true)"
[ -z "$blocked" ] && ok "event guard: 127.0.0.1 is in neither sip-auth-fail nor sip-auth-ip" \
  || bad "the event guard blocked 127.0.0.1 ($(paste -sd';' - <<<"$blocked")): vox-gateway reaches nothing until it is removed (iptables -D <chain> -s 127.0.0.1/32 -j DROP) and the wrong password found"
IFS=: read -r allow refs grefs apps <<<"$(q "select (select count(*) from v_access_control_nodes n join v_access_controls c using (access_control_uuid) where c.access_control_name = 'photonvox-local' and n.node_type = 'allow' and n.node_cidr = '127.0.0.1/32') || ':' || (select count(*) from v_sip_profile_settings where sip_profile_setting_value ~* 'photonvox-local') || ':' || (select count(*) from v_sofia_global_settings where global_setting_value ~* 'photonvox-local') || ':' || (select count(*) from v_sip_profiles where sip_profile_name = 'apps')")"
[ "$refs:$grefs" = 0:0 ] && ok "no SIP profile or global setting applies photonvox-local" || bad "photonvox-local is applied ($refs profile settings, $grefs global): remove that at once"
if [ "${apps:-0}" != 0 ]; then
  [ "$allow" = 1 ] && ok "event guard: 127.0.0.1 allowed (photonvox-local) while the apps rows exist" \
    || bad "the apps rows exist but photonvox-local does not allow exactly 127.0.0.1/32: one wrong gateway password would block localhost"
fi
f2b="$(on 'bash -s' <<'REMOTE'
for j in $(fail2ban-client status 2>/dev/null | sed -n 's/.*Jail list:[[:space:]]*//p' | tr ',' ' '); do
  b=$(fail2ban-client status "$j" | grep 'Banned IP list' | grep -cE '(^|[[:space:]])127\.0\.0\.1([[:space:]]|$)' || true)
  i=0
  fail2ban-client get "$j" ignoreself 2>/dev/null | grep -i true > /dev/null && i=1
  fail2ban-client get "$j" ignoreip 2>/dev/null | grep -E '127\.0\.0\.' > /dev/null && i=1
  echo "$j $b $i"
done
REMOTE
)"
banned="$(awk '$2 != 0 { print $1 }' <<<"$f2b")"
[ -z "$banned" ] && ok "fail2ban: 127.0.0.1 banned in none of its $(grep -c . <<<"$f2b" || true) jails" || bad "fail2ban banned 127.0.0.1 in: $(paste -sd, - <<<"$banned")"
if [ "${apps:-0}" != 0 ]; then
  open="$(awk '$3 == 0 { print $1 }' <<<"$f2b")"
  [ -z "$open" ] && ok "fail2ban ignores 127.0.0.1 in every jail" || bad "fail2ban could ban 127.0.0.1 (no ignoreself or ignoreip) in: $(paste -sd, - <<<"$open")"
fi

# vox-gateway's admin port (8782) answers 10.10.0.80 only: every INPUT accept that could take TCP 8782 names 10.10.0.80/32, and this
# runner (not 10.10.0.80) gets no answer.
wide="$(on 'iptables -S INPUT' | awk '/^-A INPUT / && / -j ACCEPT/ {
  if ($0 ~ / -i lo / || $0 ~ /(ESTABLISHED|RELATED)/ || $0 ~ / -p (icmp|udp) /) next
  ports = ""; for (i = 1; i < NF; i++) if ($i == "--dport" || $i == "--dports") ports = $(i + 1)
  covers = (ports == "")
  n = split(ports, list, ",")
  for (j = 1; j <= n; j++) { if (split(list[j], r, ":") == 2) { if (8782 >= r[1] + 0 && 8782 <= r[2] + 0) covers = 1 } else if (list[j] == "8782") covers = 1 }
  if (covers && $0 !~ / -s 10\.10\.0\.80\/32 /) print }')"
[ -z "$wide" ] && ok "iptables: TCP 8782 is accepted from 10.10.0.80 only" || bad "iptables accepts TCP 8782 from others: $(paste -sd';' - <<<"$wide")"
if timeout 3 bash -c "exec 3<>/dev/tcp/$HOST/8782" 2>/dev/null; then bad "$HOST:8782 answers this runner, which is not 10.10.0.80"
else ok "$HOST:8782 does not answer this runner$(awk '$5 ~ /:8782$/ { f = 1 } END { if (!f) printf " (nothing listens on it)" }' <<<"$socks")"; fi
wild="$(awk '$5 ~ /^(0\.0\.0\.0|\*|\[::\]|::):8782$/' <<<"$socks")"
[ -z "$wild" ] && ok "nothing listens on 8782 on every address" || bad "something listens on 8782 on every address: $wild"

# coturn: only FreeSWITCH's media address may be a peer, auth by the shared secret, listening on the engine's address only. The peer and
# auth lines are read one by one: the file holds the secret.
if on 'test -f /etc/turnserver.conf'; then
  peers="$(on "grep -E '^(denied|allowed)-peer-ip=|^use-auth-secret\$|^no-auth\$' /etc/turnserver.conf" || true)"
  grep -qx 'denied-peer-ip=0.0.0.0-255.255.255.255' <<<"$peers" && grep -qx 'denied-peer-ip=::-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff' <<<"$peers" \
    && ok "coturn denies every IPv4 and IPv6 peer by default" || bad "coturn does not deny every peer by default"
  allowed="$(grep '^allowed-peer-ip=' <<<"$peers" || true)"
  [ "$allowed" = "allowed-peer-ip=$MEDIA_IP" ] && ok "coturn allows one peer: FreeSWITCH's media address $MEDIA_IP" \
    || bad "coturn's allowed peers are not exactly $MEDIA_IP: $(paste -sd, - <<<"${allowed:-none}")"
  grep -qx 'use-auth-secret' <<<"$peers" && ! grep -qx 'no-auth' <<<"$peers" && ok "coturn takes only the shared secret's credentials" \
    || bad "coturn is not on use-auth-secret alone"
  tsocks="$(awk '/"turnserver"/ { a = $5; sub(/:[0-9]+$/, "", a); print a }' <<<"$socks" | sort -u)"
  [ "$tsocks" = "$MEDIA_IP" ] && ok "coturn listens on the engine's address $MEDIA_IP only" || bad "coturn listens on: $(paste -sd, - <<<"${tsocks:-nothing}")"
else
  ok "coturn: not installed (nothing to check)"
fi

exit $fail
