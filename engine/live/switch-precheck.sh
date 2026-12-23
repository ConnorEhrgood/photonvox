#!/usr/bin/env bash
# Before FreeSWITCH's files are swapped (docs/ENGINE-UPGRADE.md, part 1): what this engine is and has, as far as the rehearsal on staging depended on
# it. Runs ON the engine, as root; READ ONLY, and prints no secret.
#   switch-precheck.sh <switch-<version>.tar.gz>        the package switch-files.sh is to install
# STOP: do not swap before somebody understood it (and the script exits 1). LOOK: goes ahead, but the evening is planned with it. Everything else is
# for reading, and for comparing with switch-aftercheck.sh.
# Written by the staging trial of 2026-12-22/23, where 1.11.1 became 1.11.5 (docs/ENGINE-UPGRADE.md, 1b has what it showed).
set -uo pipefail
F=${1:?usage: switch-precheck.sh <switch-<version>.tar.gz>}; [ -s "$F" ] || { echo "STOP: no package $F"; exit 1; }
R=${SWITCH_ROOT:-}                        # engine/tests only
FROM='1\.11\.1-release+git~20260526T204126Z~c2c59645f6'          # the build that was rehearsed
bad=0
stop() { echo "STOP: $*"; bad=1; }
q() { ( cd / && runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 -c "$1" ) || echo "?"; }
fs() { fs_cli -x "$1"; }
have=$(tar -tzf "$F" | sed -n 's#^\(\./\)\?usr/lib/freeswitch/mod/\(.*\.so\)$#\2#p' | sort)
[ -n "$have" ] || stop "$F holds no FreeSWITCH modules"

echo "host: $(hostname) $(hostname -I)"
echo "system: $(. "$R/etc/os-release"; echo "$PRETTY_NAME"), $(dpkg --print-architecture), glibc $(ldd --version | head -n 1 | grep -oE '[0-9.]+$'), $(nproc) cores"
[ "$(. "$R/etc/os-release"; echo "$VERSION_ID")" = 12 ] || stop "not Debian 12: the copied build does not fit"
free -m | awk '/Mem/ { print "memory: " $2 " MB, available " $7 }'
disk=$(df -Pm "$R/" | awk 'NR == 2 { print $4 }'); echo "disk: $disk MB free"; [ "$disk" -ge 1500 ] || stop "less than 1500 MB of disk free"

echo "engine: $(fs version | head -n 1); up: $(fs status | head -n 1)"
fs version | grep -q "$FROM" || stop "not the 1.11.1 build that was rehearsed"
P=$(pgrep -x freeswitch | head -n 1)
echo "command: $(tr '\0' ' ' < "$R/proc/$P/cmdline")"
tr '\0' '\n' < "$R/proc/$P/cmdline" | grep -qx -- -nonat || stop "FreeSWITCH was started without -nonat: it then looks for a router at every start, which uses other libraries in the new version, takes seconds, and was not rehearsed"
echo "unit: $(systemctl show freeswitch -p FragmentPath --value) $(systemctl show freeswitch -p DropInPaths --value)"
systemctl cat freeswitch | grep -E '^(ExecStart|Timeout|Restart|User|EnvironmentFile|Limit(RT|NOF))' | sed 's/^/  /'
outside=$(sed -nE 's/.*data="(external_(sip|rtp)_ip)=([^"]*)".*/\1=\3/p' "$R/etc/freeswitch/vars.xml" | sed -E 's/=autonat:.*/=autonat:<address>/; s/=stun:.*/=STUN/; s/=[0-9.]+$/=<address>/' | paste -sd' ' -)
echo "outside addresses (the kind only): $outside"
case $outside in *STUN*) stop "an outside address comes from a STUN server: not rehearsed" ;; esac
echo "profiles and trunks:"; fs 'sofia status' | awk -F'\t' '/\t(profile|gateway|alias)\t/ { gsub(/ +/, "", $1); print "  " $1 " " $2 " " $NF }'
echo "calls: $(fs 'show channels count' | tr -d '\n')"
by=$(fs 'show registrations as json' | python3 -I -c '
import collections, json, sys
n = collections.Counter(str(r.get("network_proto")).lower() for r in json.load(sys.stdin).get("rows", []))
print(sum(v for k, v in n.items() if k != "udp"), dict(n))')
echo "phones registered, by transport: ${by#* }"
case ${by%% *} in
  0) ;;
  '') stop "the registrations could not be read" ;;
  *) echo "LOOK: ${by%% *} phone(s) on TCP or TLS. Their connection ends with the restart. They do not ring until they connect again by themselves (minutes: their keep-alive"
     echo "      or registration time), and stay in the list meanwhile. A call FROM them works once they have. Plan for it, or restart those phones afterward" ;;
esac
echo "desk phones behind a router (their contact names another address than they come from): $(fs 'sofia xmlstatus profile internal reg' | python3 -I -c '
import re, sys
r = re.findall(r"<contact>(.*?)</contact>.*?<network-ip>(.*?)</network-ip>", sys.stdin.read(), re.S)
print(sum(ip not in c.split("fs_nat")[0] for c, ip in r), "of", len(r))')"

lost=$(comm -23 <(fs 'show modules' | grep -oE '/usr/lib/freeswitch/mod/mod_[a-z0-9_]+\.so' | xargs -r -n1 basename | sort -u) <(echo "$have") | paste -sd' ' -)
[ -z "$lost" ] && echo "modules: every one that is loaded is in the package" || stop "loaded here and not in the package: $lost"
lost=$(comm -23 <(cd "$R/usr/lib/freeswitch/mod" && ls | grep '\.so$' | sort) <(echo "$have") | paste -sd' ' -)
[ -z "$lost" ] || stop "module files here that the package does not have (somebody added them): $lost"
if [ -d "$R/usr/src/freeswitch-1.11" ]; then
  n=$(git -C "$R/usr/src/freeswitch-1.11" status --short --untracked-files=no 2> /dev/null | wc -l)
  [ "$n" = 0 ] && echo "source: no changes of ours" || stop "$n changed file(s) in the source this engine was built from: a patch nobody wrote down"
fi

chat="$(q "select count(*) from v_sip_profile_settings s join v_sip_profiles p using (sip_profile_uuid) where p.sip_profile_enabled is true and s.sip_profile_setting_name = 'enable-chat' and s.sip_profile_setting_value = 'false' and s.sip_profile_setting_enabled is true") of $(q "select count(*) from v_sip_profiles where sip_profile_enabled is true")"
echo "text messages off on $chat profiles; xml_disable_dtd=$(fs 'global_getvar xml_disable_dtd' | tr -d '\n')"
[[ "$chat" =~ ^([1-9][0-9]*)\ of\ ([0-9]+)$ ]] && [ "${BASH_REMATCH[1]}" = "${BASH_REMATCH[2]}" ] && [ "$(fs 'global_getvar xml_disable_dtd' | tr -d '[:space:]')" = true ] || stop "text messages or DTDs are not off (docs/ENGINE-CHAT-OFF.md): the way back needs both"
for v in rtp_auto_adjustment_wait_for_advertised_ms rtp_packet_not_advertised_reject_threshold rtp_secure_media_inbound; do
  x=$(fs "global_getvar $v" | tr -d '\n'); case $x in ''|-ERR*) ;; *) stop "$v=$x: harms desk phones on the new version; it stays off (docs/ENGINE-UPGRADE.md, 1c)" ;; esac
done
# Names only: this configuration holds the trunks' passwords.
pinged=$(fs 'xml_locate configuration configuration name sofia.conf' | python3 -I -c '
import re, sys
t = sys.stdin.read()
print(*[n for n, b in re.findall(r"<gateway name=\"([^\"]*)\"(.*?)</gateway>", t, re.S) if re.search(r"name=\"ping\" value=\"[1-9]", b)]) if "<profile" in t else print("?")')
[ "$pinged" != '?' ] || { stop "the trunks could not be read"; pinged=''; }
for g in $pinged; do
  n=$(q "select count(*) from v_dialplans where dialplan_enabled is true and dialplan_xml like '%$g%'"); d=$(q "select count(*) from v_gateways where gateway_uuid::text = '$g' and description like 'PhotonVox probe: %'")
  [ "$n:$d" = 0:1 ] && echo "trunks: $g is a probe, and no dial plan names it" || stop "trunk $g is pinged: when the ping goes unanswered FreeSWITCH refuses every call on it, 911 included. Take the ping off"
done
[ -n "$pinged" ] || [ $bad = 1 ] || echo "trunks: none is pinged"
echo "dial plans with <regex> conditions (their \$1 was fixed in 1.11.4: look at each): $(q "select count(*) from v_dialplans where dialplan_xml like '%<regex%'")"
echo "dial plans that use deflect or enum (changed): $(q "select count(*) from v_dialplans where dialplan_enabled is true and dialplan_xml ~ 'application=\"(deflect|enum)\"'")"
missing=''; for p in libsrtp2-1 libminiupnpc17 libnatpmp1; do dpkg -s $p > /dev/null 2>&1 || missing="$missing $p"; done
[ -z "$missing" ] && echo "packages: the three the new build needs are here" || stop "packages missing:$missing (docs/ENGINE-UPGRADE.md, 1d; normal on the first look)"
[ $bad = 0 ] && echo "ok    nothing here differs from what was rehearsed"
exit $bad
