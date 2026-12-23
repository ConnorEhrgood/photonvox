#!/usr/bin/env bash
# A customer building's public address, known to FusionPBX's event guard (December audit 2026-12-22, VOX-B-4). Runs ON the engine, as root; NEVER
# run on a real engine yet, on CT 600 only with Connor's go for each command:
#   site-allow.sh check [<address>]                                  read only: the buildings listed, that no SIP profile uses the list, and
#                                                                    whether the guard blocks an address now (every listed one, or the one given)
#   site-allow.sh add <address> "<whose>" --target <hostname>        one address (a single IPv4 one: a building's own router)
#   site-allow.sh remove <address> --target <hostname>
# Why: the guard blocks an address in the firewall after ONE failed sign-in, unless some phone there is signed in at that moment or an access list
# allows the address. A building's phones share one address. So a phone left with an old password, trying first after the internet came back,
# would cut off every phone in the building, 911 included, until somebody removes the block by hand. The guard reads the list from the
# database at each failure (event_guard_service.php, allow_access_control), so `add` works at once and FreeSWITCH is not touched.
# It is a list of its own, `photonvox-sites`, that NO SIP profile may ever apply. Never `providers`: a profile skips the password for an address in
# that one. An address here still needs every password; the only thing it loses is the guard's block after a wrong one (fail2ban's own limits
# stay), so list only a customer's fixed address, and take it away when they leave it.
set -euo pipefail
usage() { echo 'usage: site-allow.sh check [<address>] | add <address> "<whose>" --target <hostname> | remove <address> --target <hostname>' >&2; exit 2; }
CMD=${1:-} IP='' WHOSE='' TARGET=''
case "$CMD" in
  check) [ $# -le 2 ] || usage; IP=${2:-} ;;
  add) { [ $# = 5 ] && [ "$4" = --target ]; } || usage; IP=$2 WHOSE=$3 TARGET=$5 ;;
  remove) { [ $# = 4 ] && [ "$3" = --target ]; } || usage; IP=$2 TARGET=$4 ;;
  *) usage ;;
esac
LIST=photonvox-sites
CACHE_DIR=${CACHE_DIR:-/var/cache/fusionpbx}
q() { ( cd / && runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 "$@" ); }
if [ -n "$IP" ]; then
  python3 -I -c '
import ipaddress, sys
try: a = ipaddress.IPv4Address(sys.argv[1])
except ValueError: sys.exit("an IPv4 address of one building, such as 203.0.113.7 (no range)")
sys.exit(0 if a.is_global or a in ipaddress.ip_network("203.0.113.0/24") else "not a public address: the guard never blocks those, or they are no building")' "$IP" || exit 2
fi
if [ "$CMD" != check ]; then
  H=$(hostname); [ "$TARGET" = "$H" ] || { echo "STOP: this is $H, not $TARGET; nothing was done" >&2; exit 1; }
fi
used() { q -c "select string_agg(w, ', ') from (select p.sip_profile_name || ' (' || s.sip_profile_setting_name || ')' w from v_sip_profile_settings s join v_sip_profiles p using (sip_profile_uuid) where s.sip_profile_setting_value ~* '$LIST' union all select 'global ' || global_setting_name from v_sofia_global_settings where global_setting_value ~* '$LIST') x"; }
listed() { q -F' ' -c "select split_part(n.node_cidr, '/', 1), coalesce(n.node_description, '') from v_access_control_nodes n join v_access_controls a using (access_control_uuid) where a.access_control_name = '$LIST' and n.node_type = 'allow' order by 1"; }
blocked() { { iptables -S sip-auth-fail; iptables -S sip-auth-ip; } 2> /dev/null | grep -F -- "-s $1/32 " || true; }
look() {   # look <address> <whose>: is it blocked now
  local b; b=$(blocked "$1")
  if [ -z "$b" ]; then echo "ok    $1${2:+ ($2)} is not blocked"
  else echo "FAIL  $1${2:+ ($2)} IS BLOCKED: no phone there can sign in or call. Remove it: $(sed 's/^-A /iptables -D /' <<<"$b" | paste -sd';' -)"; return 1; fi
}
show() {
  local bad=0 u n=0 a w; u=$(used)
  [ -z "$u" ] && echo "ok    no SIP profile applies $LIST" || { echo "FAIL  $u applies $LIST: take that out at once, or addresses in it need no password"; bad=1; }
  while read -r a w; do [ -n "$a" ] || continue; n=$((n + 1)); look "$a" "$w" || bad=1; done < <(listed)
  echo "      $n building(s) listed"
  [ -z "$IP" ] || grep -q "^$IP " <<<"$(listed) " || look "$IP" "not listed" || bad=1
  return $bad
}
case "$CMD" in
  check) show ;;
  add)
    [ -n "$WHOSE" ] && [[ "$WHOSE" != *[\'\\]* ]] && [ ${#WHOSE} -le 80 ] || { echo "say whose building it is, in a few plain words without quotes" >&2; exit 2; }
    [ -z "$(used)" ] || { show; exit 1; }
    q > /dev/null <<SQL
begin;
insert into v_access_controls (access_control_uuid, access_control_name, access_control_default, access_control_description, insert_date)
  select gen_random_uuid(), '$LIST', 'deny', 'PhotonVox: customers'' buildings, for the event guard only. NO SIP profile may apply this list', now()
  where not exists (select 1 from v_access_controls where access_control_name = '$LIST');
insert into v_access_control_nodes (access_control_node_uuid, access_control_uuid, node_type, node_cidr, node_description, insert_date)
  select gen_random_uuid(), access_control_uuid, 'allow', '$IP/32', '$WHOSE', now() from v_access_controls a where access_control_name = '$LIST'
  and not exists (select 1 from v_access_control_nodes n where n.access_control_uuid = a.access_control_uuid and n.node_cidr = '$IP/32');
commit;
SQL
    show ;;
  remove)
    q -c "delete from v_access_control_nodes where node_cidr = '$IP/32' and access_control_uuid in (select access_control_uuid from v_access_controls where access_control_name = '$LIST')" > /dev/null
    rm -f "$CACHE_DIR/switch.allowed.$IP" "$CACHE_DIR/switch:allowed:$IP"        # the guard also remembers an address it once allowed
    echo "removed: $IP"; show ;;
esac
