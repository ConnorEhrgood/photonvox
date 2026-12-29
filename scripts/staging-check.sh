#!/usr/bin/env bash
# Staging never reaches a carrier (since 2026-11-13; docs/ENGINE.md, staging), and A1's pieces open nothing (docs/A1-PLAN.md §12.6). Run from
# the runner; read-only apart from two test packets that the staging guard drops on the way out, and one TCP connection attempt from the
# runner to <staging>:8782 (vox-gateway's admin port must not answer it). Fails if:
#   - Connor's guard (nftables table inet vox_guard) is missing a rule;
#   - FusionPBX or FreeSWITCH has any gateway that does not point at LXC 800 (10.10.0.80, where only SIPp answers: the upstream stand-in, also
#     for the takeover rehearsal's copy, whose gateway keeps the live one's id);
#   - a SIP INVITE from FreeSWITCH to a public address, or a packet to the HTC trunk's network, is not dropped by the guard;
#   A1 (each check passes while its piece is not installed):
#   - a SIP profile other than FusionPBX's four and `apps` runs, or FreeSWITCH listens off loopback on a SIP port other than 5060, 5080 and
#     spike 2a's 7443;
#   - FusionPBX has a fax server (CVE-2026-151154);
#   - FreeSWITCH pings a trunk that carries calls, or a setting is on that harms desk phones (docs/ENGINE-UPGRADE.md, 1c);
#   - an enabled SIP profile takes text messages (enable-chat is not false), or XML DTDs are on (docs/ENGINE-CHAT-OFF.md);
#   - the `apps` profile runs and fails engine/apps_profile.py verify-fs (SIP and WS on 127.0.0.1 only, no WSS or TLS, Opus first);
#   - 127.0.0.1 is in an event-guard chain; any profile or global setting applies photonvox-local; the apps rows exist and photonvox-local
#     does not allow exactly 127.0.0.1/32;
#   - fail2ban bans 127.0.0.1 in a jail, or (while the apps rows exist) a jail neither ignores itself nor lists 127.0.0.x in ignoreip;
#   - an INPUT accept could take TCP 8782 from anything but 10.10.0.80/32, 8782 answers this runner, or something listens on 8782 on every
#     address;
#   - coturn is installed and: does not deny every IPv4 and IPv6 peer, allows a peer other than MEDIA_IP, or allows loopback peers; takes
#     credentials other than the shared secret's (no use-auth-secret, or no-auth, lt-cred-mech, oauth, a static user= or a user database);
#     relays TCP; takes DTLS (CVE-2026-73214: no no-dtls line, or a listener on UDP 5349); has no live and saved relay drop line ahead of the lo accept (UDP from its relay ports to MEDIA_IP outside FreeSWITCH's RTP
#     range); or listens anywhere but MEDIA_IP.
# MEDIA_IP: FreeSWITCH's media address, coturn's only peer and where it listens (default: the staging host's address).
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
             echo "== global_getvar xml_disable_dtd"; on "fs_cli -x 'global_getvar xml_disable_dtd'"; echo
             echo "== ss"; echo "$socks"; } | python3 "$(dirname "$0")/../engine/apps_profile.py" verify-fs || true)
else
  ok "apps profile: not running (nothing to check)"
fi

# Until FreeSWITCH is 1.11.5 (docs/ENGINE-CHAT-OFF.md): SIP text messages off on every profile, XML DTDs off, in the rows and in the engine.
# FreeSWITCH has both the other way by default, so a new build, a restore or a profile added by hand could bring them back.
chat="$(q "select coalesce(string_agg(p.sip_profile_name, ',' order by p.sip_profile_name), '') from v_sip_profiles p where p.sip_profile_enabled is true and coalesce((select string_agg(s.sip_profile_setting_value, ',') from v_sip_profile_settings s where s.sip_profile_uuid = p.sip_profile_uuid and s.sip_profile_setting_name = 'enable-chat' and s.sip_profile_setting_enabled is true), '') <> 'false'")"
[ -z "$chat" ] && ok "SIP text messages are off on every enabled SIP profile (enable-chat=false)" || bad "SIP text messages are ON (no enable-chat=false) on: $chat; engine/live/chat-off"
dtd="$(on "fs_cli -x 'global_getvar xml_disable_dtd'" | tr -d '[:space:]')" row="$(q "select count(*) from v_vars where var_name = 'xml_disable_dtd' and var_command = 'set' and var_value = 'true' and var_enabled is true")"
[ "$dtd" = true ] && [ "$row" = 1 ] && ok "XML DTDs are off, now and after a restart (xml_disable_dtd)" || bad "XML DTDs are not off for good: xml_disable_dtd is '${dtd:-not set}' in the engine, $row row(s) keep it; engine/live/chat-off"

# No trunk is pinged: when the ping goes unanswered FreeSWITCH refuses every call on it (measured here 2026-12-23). A probe that no dial plan
# names may be (engine/live/gateway-probe.sh). And none of the settings that harm desk phones (docs/ENGINE-UPGRADE.md, 1c).
pinged="$(q "select coalesce(string_agg(g.gateway, ', ' order by g.gateway), '') from v_gateways g where g.enabled is true and coalesce(g.ping::text, '') ~ '^[1-9]' and (coalesce(g.description, '') not like 'PhotonVox probe: %' or exists (select 1 from v_dialplans d where d.dialplan_xml like '%' || g.gateway_uuid || '%'))")"
[ -z "$pinged" ] && ok "FreeSWITCH pings no trunk that carries calls" || bad "FreeSWITCH pings $pinged: one unanswered ping, and every call on it is refused, 911 too; take the ping off"
harm="$(q "select coalesce(string_agg(var_name || '=' || coalesce(var_value, ''), ', ' order by var_name), '') from v_vars where var_enabled is true and var_name in ('rtp_auto_adjustment_wait_for_advertised_ms', 'rtp_packet_not_advertised_reject_threshold', 'rtp_secure_media_inbound')")"
[ -z "$harm" ] && ok "none of the settings that harm desk phones is on" || bad "$harm: harms desk phones (docs/ENGINE-UPGRADE.md, 1c); take it off"

# No fax server: in FusionPBX 5.5.12 an incoming fax call can run commands on the engine (CVE-2026-151154; docs/ENGINE-UPGRADE.md, 3).
fax="$(q "select count(*) from v_fax")"
[ "$fax" = 0 ] && ok "no fax server (CVE-2026-151154)" || bad "$fax fax server(s): an incoming fax call can run commands on the engine until FusionPBX is 5.7.2 (CVE-2026-151154)"

# The event guard (SPIKES §2e): 127.0.0.1 is never blocked, it is allowed by photonvox-local whenever the apps rows exist, and no profile
# applies that list (an applied list would let localhost skip digest).
blocked="$(on 'iptables -S sip-auth-fail 2>/dev/null; iptables -S sip-auth-ip 2>/dev/null; true' | grep -E -- '-s 127\.0\.0\.1(/32)? ' || true)"
[ -z "$blocked" ] && ok "event guard: 127.0.0.1 is in neither sip-auth-fail nor sip-auth-ip" \
  || bad "the event guard blocked 127.0.0.1 ($(paste -sd';' - <<<"$blocked")): vox-gateway reaches nothing until it is removed (iptables -D <chain> -s 127.0.0.1/32 -j DROP) and the wrong password found"
IFS=: read -r allow refs grefs apps <<<"$(q "select (select count(*) from v_access_control_nodes n join v_access_controls c using (access_control_uuid) where c.access_control_name = 'photonvox-local' and n.node_type = 'allow' and n.node_cidr = '127.0.0.1/32') || ':' || (select count(*) from v_sip_profile_settings where sip_profile_setting_value ~* 'photonvox-(local|sites)') || ':' || (select count(*) from v_sofia_global_settings where global_setting_value ~* 'photonvox-(local|sites)') || ':' || (select count(*) from v_sip_profiles where sip_profile_name = 'apps')")"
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

# coturn: only FreeSWITCH's media address may be a peer, and only on FreeSWITCH's RTP range; auth by the shared secret alone; listening on the
# engine's address only. Lines that hold no secret are read one by one; lines that can (static users, user databases) are only counted on
# the engine: the file holds the shared secret.
if on 'test -f /etc/turnserver.conf'; then
  peers="$(on "grep -E '^(denied|allowed)-peer-ip=|^(min|max)-port=[0-9]+\$|^(use-auth-secret|no-auth|lt-cred-mech|oauth|no-tcp-relay|no-dtls|allow-loopback-peers)\$' /etc/turnserver.conf" || true)"
  users="$(on "grep -cE '^(user|userdb|psql-userdb|mysql-userdb|mongo-userdb|redis-userdb)=' /etc/turnserver.conf" || true)"
  grep -qx 'denied-peer-ip=0.0.0.0-255.255.255.255' <<<"$peers" && grep -qx 'denied-peer-ip=::-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff' <<<"$peers" \
    && ok "coturn denies every IPv4 and IPv6 peer by default" || bad "coturn does not deny every peer by default"
  allowed="$(grep '^allowed-peer-ip=' <<<"$peers" || true)"
  [ "$allowed" = "allowed-peer-ip=$MEDIA_IP" ] && ! grep -qx 'allow-loopback-peers' <<<"$peers" && ok "coturn allows one peer: FreeSWITCH's media address $MEDIA_IP" \
    || bad "coturn's allowed peers are not exactly $MEDIA_IP: $(paste -sd, - <<<"${allowed:-none}")$(grep -qx 'allow-loopback-peers' <<<"$peers" && echo ', and loopback (allow-loopback-peers)')"
  other="$(grep -xE 'no-auth|lt-cred-mech|oauth' <<<"$peers" | paste -sd, - || true)"
  grep -qx 'use-auth-secret' <<<"$peers" && [ -z "$other" ] && [ "${users:-0}" = 0 ] && ok "coturn takes only the shared secret's credentials" \
    || bad "coturn is not on use-auth-secret alone (${other:-no other mechanism}; ${users:-?} static user or user-database lines)"
  grep -qx 'no-tcp-relay' <<<"$peers" && ok "coturn relays UDP only (no-tcp-relay)" || bad "coturn may relay TCP (no no-tcp-relay)"
  grep -qx 'no-dtls' <<<"$peers" && ! awk '/"turnserver"/ { print $1 " " $5 }' <<<"$socks" | grep -q '^udp .*:5349$' && ok "coturn takes no DTLS (CVE-2026-73214)" \
    || bad "coturn takes DTLS (no no-dtls line, or it listens on UDP 5349): CVE-2026-73214; engine/coturn/install.sh writes the line"
  # The relay drop line (engine/staging/a1-firewall.sh): coturn checks a peer's address and never its port, so this line keeps relayed UDP
  # to FreeSWITCH's RTP range. Built from coturn's own min-port/max-port and switch.conf.xml's RTP range, and looked for live (ahead of
  # FusionPBX's lo accept, or it does nothing) and in rules.v4.
  rmin="$(sed -n 's/^min-port=//p' <<<"$peers" | tail -n 1)" rmax="$(sed -n 's/^max-port=//p' <<<"$peers" | tail -n 1)"
  relay="$(on "bash -s -- $MEDIA_IP ${rmin:-none} ${rmax:-none}" <<'REMOTE'
f=/etc/freeswitch/autoload_configs/switch.conf.xml
get() { [ -f $f ] && sed -n "s/^[[:space:]]*<param name=\"$1\" value=\"\([0-9]*\)\".*/\1/p" $f | tail -n 1 || true; }
s=$(get rtp-start-port); e=$(get rtp-end-port); s=${s:-16384}; e=${e:-32768}
line="-A INPUT -d $1/32 -i lo -p udp -m udp --sport $2:$3 ! --dport $s:$e -m comment --comment photonvox-a1-turn-relay -j DROP"
n=$(iptables -S INPUT | grep -nxF -- "$line" | head -n 1 | cut -d: -f1)
lo=$(iptables -S INPUT | grep -nxF -- '-A INPUT -i lo -j ACCEPT' | head -n 1 | cut -d: -f1)
saved=no; grep -qxF -- "$line" /etc/iptables/rules.v4 2> /dev/null && saved=yes
echo "${n:-0} ${lo:-0} $saved $s:$e"
REMOTE
)" || true
  read -r rn rlo rsaved rtp <<<"$relay"
  if [ "${rn:-0}" != 0 ] && { [ "${rlo:-0}" = 0 ] || [ "$rn" -lt "$rlo" ]; } && [ "${rsaved:-}" = yes ]; then
    ok "coturn's relay reaches $MEDIA_IP on FreeSWITCH's RTP range ${rtp:-?} only (UDP from relay ports $rmin-$rmax to other ports dropped, ahead of the lo accept, saved)"
  else
    bad "no relay drop line for coturn (UDP over lo from ${rmin:-?}-${rmax:-?} to $MEDIA_IP outside ${rtp:-the RTP range}; live line ${rn:-?}, lo accept line ${rlo:-?}, saved ${rsaved:-?}): a TURN client reaches every UDP port on $MEDIA_IP; engine/staging/a1-firewall.sh apply"
  fi
  tsocks="$(awk '/"turnserver"/ { a = $5; sub(/:[0-9]+$/, "", a); print a }' <<<"$socks" | sort -u)"
  [ "$tsocks" = "$MEDIA_IP" ] && ok "coturn listens on the engine's address $MEDIA_IP only" || bad "coturn listens on: $(paste -sd, - <<<"${tsocks:-nothing}")"
else
  ok "coturn: not installed (nothing to check)"
fi

# /tmp keeps its sticky, world-writable mode: an archive of "." extracted into /tmp once left it 755 on CT 610 (2026-12-12), and apt
# and every non-root writer then failed.
m=$(on "stat -c %a /tmp")
[ "$m" = 1777 ] && ok "/tmp is 1777" || bad "/tmp is $m, not 1777 (chmod 1777 /tmp)"
exit $fail
