#!/usr/bin/env bash
# GATE A1a (docs/DEPLOY.md; written by A1's P12 on 2026-12-12, first run 2026-12-20): the read-only checks on
# the live engine (CT 600) before anything of A1 is installed there, and after each step. Runs ON CT 600 from /root/photon-changes. It reads
# and prints; it changes nothing (no iptables write, no SQL write, no fs_cli command that changes state, no file written).
#   a1-check.sh
# What it prints, each with what GATE A1a needs to see:
#   - versions: FreeSWITCH and FusionPBX (5.5.12: the apps render and the dial-string template were read on that version, SPIKES §2e)
#   - the ports A1 takes are free (5190, 5191: the apps profile; 8443, 8782: vox-gateway; 3478, 5349: coturn), or already ours
#   - SIP profiles running (internal, external, htc and their IPv6 twins, ENGINE.md), internal's media addresses (EXT-RTP-IP is what devices
#     must reach: behind NAT, the public address), registrations and calls now, and registrations whose address is that public one (0
#     expected: a1-firewall.sh's nat lines deliver on the host what FreeSWITCH sends from its RTP range to the public address's ports
#     49152-49407, coturn's relay ports)
#   - the domain dial string (v_default_settings domain/dial_string) is the one PhotonVox's app-only dial string was made from (SPIKES §2e,
#     A1-PLAN §9.6), and how many extensions set their own (PhotonVox's rows hold NULL)
#   - Opus: mod_opus loaded and listed by `show codec` (engine/staging/webrtc.sh apply loads and persists it otherwise)
#   - the firewall: INPUT's policy, vox-agent's 8781 accept (A1's anchor), `-i lo -j ACCEPT` after it, any photonvox-a1-* line already there,
#     and, once coturn is set up behind NAT (external-ip in /etc/turnserver.conf), whether its two nat lines are live (STOP when not)
#   - the event guard and fail2ban never hold 127.0.0.1 (the gateway's first wrong password would otherwise block localhost: SPIKES §2e)
#   - FreeSWITCH's RTP range (coturn's relay ports 49152-49407 must be outside it)
#   - no trunk that FreeSWITCH pings, and no setting that harms desk phones: a FAIL line, and this script exits 1 (every other line is for reading)
#   - snmpd: what it listens on and whether a community line is there (A1-PLAN §16: bind it to 127.0.0.1 in the same window)
#   - memory, cores and load (A1-PLAN §16 "Capacity": measured before GATE A1a)
set -uo pipefail
bad=0
TURN_CONF=${TURN_CONF:-/etc/turnserver.conf}     # given in the environment by engine/tests only
section() { printf '\n== %s\n' "$1"; }
psql_() { ( cd / && runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 -c "$1" ) 2>&1; }
DEFAULT_DIAL='{sip_invite_domain=${domain_name},leg_timeout=${call_timeout},presence_id=${dialed_user}@${dialed_domain}}${sofia_contact(*/${dialed_user}@${dialed_domain})}'

section "versions"
fs_cli -x version 2>&1 | head -n 1
sed -n "s/.*return '\([0-9.]*\)'.*/fusionpbx \1/p" /var/www/fusionpbx/core/software/resources/classes/software.php 2> /dev/null | head -n 1

section "ports A1 takes (5190 5191 8443 8782 3478 5349)"
ss -H -lntup 2> /dev/null | awk '$5 ~ /:(5190|5191|8443|8782|3478|5349)$/ { print "  in use: " $1 " " $5 " " $7; n++ } END { if (!n) print "  all free" }'

section "SIP profiles and media"
fs_cli -x 'sofia status' 2>&1 | grep -E '[[:space:]]profile[[:space:]]' | sed 's/^/  /'
fs_cli -x 'sofia status profile internal' 2>&1 | grep -iE '^(RTP-IP|EXT-RTP-IP|SIP-IP|EXT-SIP-IP)[[:space:]]' | sed 's/^/  internal /'
echo "  registrations $(fs_cli -x 'show registrations count' 2>&1 | grep -oE '[0-9]+ total' | head -n 1), calls $(fs_cli -x 'show calls count' 2>&1 | grep -oE '[0-9]+ total' | head -n 1)"
pub=$(fs_cli -x 'sofia status profile internal' 2>&1 | awk -F'\t' 'tolower($1) ~ /^ext-rtp-ip[[:space:]]*$/ { gsub(/[[:space:]]/, "", $2); print $2; exit }')
[ -z "$pub" ] || echo "  registrations from the public address $pub (0 expected): $(fs_cli -x 'show registrations' 2>&1 | awk -F, -v ip="$pub" '$6 == ip' | wc -l)"

section "text messages and DTDs (docs/ENGINE-CHAT-OFF.md)"
echo "  enabled SIP profiles without enable-chat=false (none expected): $(psql_ "select coalesce(string_agg(p.sip_profile_name, ',' order by p.sip_profile_name), 'none') from v_sip_profiles p where p.sip_profile_enabled is true and coalesce((select string_agg(s.sip_profile_setting_value, ',') from v_sip_profile_settings s where s.sip_profile_uuid = p.sip_profile_uuid and s.sip_profile_setting_name = 'enable-chat' and s.sip_profile_setting_enabled is true), '') <> 'false'")"
echo "  xml_disable_dtd in the engine (true expected): $(fs_cli -x 'global_getvar xml_disable_dtd' 2>&1 | head -n 1); rows that keep it (1 expected): $(psql_ "select count(*) from v_vars where var_name = 'xml_disable_dtd' and var_command = 'set' and var_value = 'true' and var_enabled is true")"

section "trunks and sound (docs/911-SECOND-WAY-OUT.md, docs/ENGINE-UPGRADE.md 1c)"
pinged=$(psql_ "select coalesce(string_agg(g.gateway, ', ' order by g.gateway), 'none') from v_gateways g where g.enabled is true and coalesce(g.ping::text, '') ~ '^[1-9]' and (coalesce(g.description, '') not like 'PhotonVox probe: %' or exists (select 1 from v_dialplans d where d.dialplan_xml like '%' || g.gateway_uuid || '%'))")
echo "  trunks FreeSWITCH pings (none expected): $pinged"
[ "$pinged" = none ] || { echo "  FAIL  one unanswered ping, and FreeSWITCH refuses every call on that trunk, 911 included: take the ping off"; bad=1; }
harm=$(psql_ "select coalesce(string_agg(var_name || '=' || coalesce(var_value, ''), ', ' order by var_name), 'none') from v_vars where var_enabled is true and var_name in ('rtp_auto_adjustment_wait_for_advertised_ms', 'rtp_packet_not_advertised_reject_threshold', 'rtp_secure_media_inbound')")
echo "  settings that harm desk phones (none expected): $harm"
[ "$harm" = none ] || { echo "  FAIL  take them off"; bad=1; }

section "fax (docs/ENGINE-UPGRADE.md, 3)"
echo "  fax servers (0 expected until FusionPBX is 5.7.2: CVE-2026-151154): $(psql_ "select count(*) from v_fax")"

section "dial strings"
d=$(psql_ "select default_setting_value from v_default_settings where default_setting_category = 'domain' and default_setting_subcategory = 'dial_string' and default_setting_enabled = 'true'")
if [ "$d" = "$DEFAULT_DIAL" ]; then echo "  ok    the domain dial string is FusionPBX 5.5.12's default, as staging's (SPIKES §2e)"
else echo "  DIFFERS the domain dial string is not staging's: '$d' (app only's dial string was made from staging's; stop and compare)"; fi
echo "  domain settings that override it: $(psql_ "select count(*) from v_domain_settings where domain_setting_category = 'domain' and domain_setting_subcategory = 'dial_string' and domain_setting_enabled = 'true'")"
echo "  extensions with a dial string of their own: $(psql_ "select count(*) from v_extensions where coalesce(dial_string, '') <> ''") of $(psql_ "select count(*) from v_extensions")"

section "Opus"
echo "  module_exists mod_opus: $(fs_cli -x 'module_exists mod_opus' 2>&1 | head -n 1)"
fs_cli -x 'show codec' 2>&1 | grep -qiE '(^|,)opus' && echo "  show codec lists OPUS" || echo "  show codec does NOT list OPUS (webrtc.sh apply's step)"

section "firewall"
iptables -S INPUT 2> /dev/null | head -n 1 | sed 's/^/  /'
agent=$(iptables -S INPUT 2> /dev/null | grep -nE '^-A INPUT .*10\.2\.1\.5(/32)?.*8781.*-j ACCEPT' | head -n 1 | cut -d: -f1)
lo=$(iptables -S INPUT 2> /dev/null | grep -nxF -- '-A INPUT -i lo -j ACCEPT' | head -n 1 | cut -d: -f1)
echo "  vox-agent's 8781 accept: ${agent:-NOT FOUND} (line); -i lo accept: ${lo:-NOT FOUND} (line)$([ -n "$agent" ] && [ -n "$lo" ] && [ "$agent" -lt "$lo" ] && echo ', in that order: good')"
echo "  photonvox-a1-* lines live: $(iptables -S INPUT 2> /dev/null | grep -c -- '--comment photonvox-a1-'), in nat OUTPUT: $(iptables -t nat -S OUTPUT 2> /dev/null | grep -c -- '--comment photonvox-a1-'), in rules.v4: $(grep -c -- '--comment photonvox-a1-' /etc/iptables/rules.v4 2> /dev/null)"
ext=$(sed -n 's/^[[:space:]]*external-ip=\([^/[:space:]]*\).*/\1/p' "$TURN_CONF" 2> /dev/null | tail -n 1)
if [ -n "$ext" ]; then
  n=$(iptables -t nat -S OUTPUT 2> /dev/null | grep -- '--comment photonvox-a1-turn-local' | grep -cF -- "-d $ext/32 ")
  echo "  coturn behind NAT (external-ip=$ext): its nat lines live: $n of 2$([ "$n" = 2 ] || echo "; STOP: a1-firewall.sh apply $ext")"
else
  echo "  coturn: no external-ip (no nat line needed)"
fi

section "127.0.0.1 and the event guard, fail2ban"
for c in sip-auth-fail sip-auth-ip; do
  n=$(iptables -S "$c" 2> /dev/null | grep -cE -- '-s 127\.0\.0\.1(/32)? ')
  echo "  $c holds 127.0.0.1: $([ "${n:-0}" = 0 ] && echo no || echo "YES ($n)")"
done
for j in $(fail2ban-client status 2> /dev/null | sed -n 's/.*Jail list:[[:space:]]*//p' | tr ',' ' '); do
  b=$(fail2ban-client status "$j" 2> /dev/null | sed -n 's/.*Banned IP list:[[:space:]]*//p')
  echo "  jail $j: ignoreself $(fail2ban-client get "$j" ignoreself 2> /dev/null | tail -n 1), 127.0.0.1 banned: $(grep -qw 127.0.0.1 <<<"$b" && echo YES || echo no)"
done

section "RTP range and coturn's relay ports (49152-49407)"
s=/etc/freeswitch/autoload_configs/switch.conf.xml
get() { [ -f $s ] && sed -n "s/^[[:space:]]*<param name=\"$1\" value=\"\([0-9]*\)\".*/\1/p" $s | tail -n 1; }
a=$(get rtp-start-port); b=$(get rtp-end-port); a=${a:-16384}; b=${b:-32768}
echo "  FreeSWITCH's RTP range $a-$b: $([ 49407 -lt "$a" ] || [ 49152 -gt "$b" ] && echo 'clear of the relay ports' || echo 'OVERLAPS the relay ports: stop')"

section "snmpd"
ss -H -lnup 2> /dev/null | awk '$5 ~ /:161$/ { print "  listens: " $5 " " $7; n++ } END { if (!n) print "  nothing on 161" }'
echo "  community lines in /etc/snmp/snmpd.conf: $(grep -cE '^[[:space:]]*(rocommunity|rwcommunity|com2sec)' /etc/snmp/snmpd.conf 2> /dev/null || echo 0); agentaddress: $(grep -E '^[[:space:]]*agent[Aa]ddress' /etc/snmp/snmpd.conf 2> /dev/null | head -n 1 || true)"

section "capacity"
free -m 2> /dev/null | sed 's/^/  /'
echo "  cores $(nproc 2> /dev/null), load $(cut -d' ' -f1-3 /proc/loadavg 2> /dev/null)"
exit $bad
