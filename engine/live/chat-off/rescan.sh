#!/bin/bash
# rescan.sh <profile> [--calls-ok]: makes one running SIP profile read its settings again (never a restart), and compares its state before and after.
P=$1; [[ "$P" =~ ^[A-Za-z0-9_-]+$ ]] || { echo "usage: rescan.sh <profile> [--calls-ok]"; exit 2; }
state() {
  fs_cli -x 'sofia status' | awk -F'\t' '/\t(profile|gateway)\t/{gsub(/ +/,"",$1); sub(/ [(].*/,"",$NF); print $1" "$2" "$NF}' | sort
  fs_cli -x "sofia status profile $P" | grep -E '^(Ext-RTP-IP|Ext-SIP-IP|RTP-IP|SIP-IP|BIND-URL|WS-BIND-URL)' | tr -s ' \t' ' '
  echo "registrations $(fs_cli -x 'show registrations count' | tr -dc '0-9')"
}
grep -q "^$P profile RUNNING" <<<"$(state)" || { echo "STOP: no running profile $P"; exit 1; }
C=$(fs_cli -x 'show channels count' | tr -dc '0-9'); echo "channels up: $C"
[ "$C" = 0 ] || [ "${2:-}" = --calls-ok ] || { echo "STOP: calls are up; wait, or add --calls-ok. Nothing was done"; exit 1; }
A=$(state); fs_cli -x "sofia profile $P rescan" | grep .; sleep 2; Z=$(state)
echo "channels up: $(fs_cli -x 'show channels count' | tr -dc '0-9')"; grep -E '^(registrations|Ext-)' <<<"$Z"
if [ "$A" = "$Z" ]; then echo "SAME: profiles, gateways, addresses and registrations are as before"; else echo "CHANGED:"; diff <(echo "$A") <(echo "$Z"); fi
