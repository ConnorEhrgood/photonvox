#!/usr/bin/env bash
# FreeSWITCH before and after its files are swapped (docs/ENGINE-UPGRADE.md, part 1). Runs ON the engine, as root; reads only, and writes only into the
# folder given.
#   switch-aftercheck.sh <version that must run> <folder>    the first run with a folder saves the state in it; every later one compares with that
# Run it right before the swap (1.11.1), right after it (1.11.5), 10 minutes later and the next morning. The saved lists name phones and domains: the
# folder is private (mode 700) and stays on the engine. A phone on TCP or TLS is in the list even while it cannot be reached: call it.
set -uo pipefail
N=${1:?usage: switch-aftercheck.sh <version that must run> <folder>} B=${2:?usage: switch-aftercheck.sh <version that must run> <folder>}
fs() { fs_cli -x "$1"; }
bad=0
L=${SWITCH_LOG:-/var/log/freeswitch/freeswitch.log}
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
echo "version: $(fs version | head -n 1); up: $(fs status | head -n 1)"
fs version | grep -qF "Version $N-release" || { echo "STOP: this is not $N"; bad=1; }
fs 'sofia status' | awk -F'\t' '/\t(profile|gateway)\t/ { gsub(/ +/, "", $1); sub(/ [(].*/, "", $NF); print $1 " " $2 " " $NF }' | sort > "$T/trunks"
for p in $(awk '$2 == "profile" { print $1 }' "$T/trunks"); do fs "sofia status profile $p" | grep -E '^(Ext-RTP-IP|Ext-SIP-IP|BIND-URL)' | tr -s ' \t' ' ' | sed "s/^/$p /"; done > "$T/addresses"
fs 'show registrations as json' | python3 -I -c '
import json, sys
for r in sorted(json.load(sys.stdin).get("rows", []), key=lambda r: (r["realm"], r["reg_user"])): print(r["reg_user"] + "@" + r["realm"], r["network_proto"])' > "$T/phones"
sed 's/^/  /' "$T/trunks"; echo "phones registered: $(wc -l < "$T/phones")"
if [ ! -e "$B/before.phones" ]; then
  ( umask 077; mkdir -p "$B"; for x in trunks addresses phones; do cp "$T/$x" "$B/before.$x"; done ); echo "saved in $B as the state before"
else
  for x in trunks addresses phones; do
    if diff "$B/before.$x" "$T/$x" > "$T/d"; then echo "ok    $x: as before"; else echo "LOOK  $x: changed (< before, > now)"; grep '^[<>]' "$T/d" | sed 's/^/        /'; bad=1; fi
  done
fi
echo "text messages off on $(fs 'xml_locate configuration configuration name sofia.conf' | grep -c 'name="enable-chat" value="false"') profiles, xml_disable_dtd=$(fs 'global_getvar xml_disable_dtd' | tr -d '\n')"
echo "services beside it: $(for u in vox-agent vox-gateway coturn event_guard fail2ban nginx; do printf '%s=%s ' "$u" "$(systemctl is-active "$u" 2> /dev/null)"; done)"
echo "memory of the engine: $(( $(ps -o rss= -C freeswitch | head -n 1 || echo 0) / 1024 )) MB; crash dumps: $(ls /core* /var/lib/freeswitch/core* 2> /dev/null | wc -l)"
since=$(date -d "$(systemctl show freeswitch -p ActiveEnterTimestamp --value)" '+%Y-%m-%d %H:%M:%S' 2> /dev/null || echo 0)
echo "errors in the log since the start at $since (numbers and ids as N):"
awk -v s="$since" 'match($0, /20[0-9][0-9]-[0-9-]+ [0-9:]+/) && substr($0, RSTART, 19) >= s' "$L" 2> /dev/null | grep -aE '\[(ERR|CRIT|ALERT)\]' \
  | sed -E 's/^.*\[(ERR|CRIT|ALERT)\]/[\1]/; s/[0-9a-f-]{36}/UUID/g; s/[0-9]+/N/g' | sort | uniq -c | sort -rn | head -n 12
exit $bad
