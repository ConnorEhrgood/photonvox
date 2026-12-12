#!/usr/bin/env bash
# A1's firewall lines on staging (docs/A1-PLAN.md §12.6), run by the lead from the runner over the staging key.
#   engine/staging/a1-firewall.sh check    read only: the anchors, which A1 lines are live and which are in /etc/iptables/rules.v4, the listeners
#   engine/staging/a1-firewall.sh apply    each missing line inserted live (iptables -I) right after the anchors, and rules.v4 rewritten with
#                                          the lines after the same anchors (backup rules.v4.bak-a1-<ts> first; iptables-restore --test must
#                                          pass, or nothing is written). A second run changes nothing.
#   engine/staging/a1-firewall.sh undo     the same lines taken out of both
# The anchors are SPIKES §2e's: rules.v4's "PhotonVox from LXC 800" accept (-s 10.10.0.80/32, ports 5432,8780) and, when there, the
# production demo's mgmtnet one (-s 10.2.1.5/32, the same ports) right after it. The lines (comments photonvox-a1-*):
#   tcp 8782 (vox-gateway's admin API)                from 10.10.0.80 only (the dev vox-api)
#   tcp 8443 (devices), tcp 3478 and 5349, udp 3478   from 10.10.0.80 and from the runner's address (10.10.0.11: the runner's traffic arrives
#     (TURN)                                          through py, SPIKES §2e; RUNNER_IP changes it)
# The `apps` profile binds 127.0.0.1 and needs no line. coturn's relay ports get none either: its only peer is FreeSWITCH on this host,
# which reaches them over lo. Never iptables-save (it would write fail2ban's and the event guard's chains into the file), and Connor's
# nftables guard (table inet vox_guard) is never touched. Run scripts/staging-check.sh before and after (A1-PLAN §4).
set -euo pipefail
cd "$(dirname "$0")/../.."
STAGING="${STAGING:-root@10.10.0.60}"
KEY="${KEY:-$HOME/.ssh/vox_staging}"
RUNNER_IP="${RUNNER_IP:-10.10.0.11}"
CMD=${1:-}
[ $# = 1 ] && [[ "$CMD" =~ ^(check|apply|undo)$ ]] || { echo "usage: a1-firewall.sh check|apply|undo" >&2; exit 2; }
[[ "$RUNNER_IP" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] && [ "$RUNNER_IP" != 0.0.0.0 ] || { echo "RUNNER_IP must be one IPv4 address" >&2; exit 2; }
on() { ssh -i "$KEY" -o ConnectTimeout=10 "$STAGING" "$1"; }
TS=$(date -u +%Y%m%dT%H%M%SZ)

on "bash -s -- $CMD $TS 10.10.0.80 $RUNNER_IP" <<'REMOTE'
set -euo pipefail
CMD=$1 TS=$2 LXC=$3 RUN=$4
F=/etc/iptables/rules.v4
# Written exactly as `iptables -S` prints them, so a live line and its rules.v4 line are the same text.
RULES=(
  "-A INPUT -s $LXC/32 -p tcp -m tcp --dport 8782 -m comment --comment photonvox-a1-gateway-admin -j ACCEPT"
  "-A INPUT -s $LXC/32 -p tcp -m multiport --dports 8443,3478,5349 -m comment --comment photonvox-a1-devices -j ACCEPT"
  "-A INPUT -s $LXC/32 -p udp -m udp --dport 3478 -m comment --comment photonvox-a1-turn -j ACCEPT"
  "-A INPUT -s $RUN/32 -p tcp -m multiport --dports 8443,3478,5349 -m comment --comment photonvox-a1-devices -j ACCEPT"
  "-A INPUT -s $RUN/32 -p udp -m udp --dport 3478 -m comment --comment photonvox-a1-turn -j ACCEPT"
)
ANCHOR='^-A INPUT .*-s 10\.10\.0\.80(/32)? .*5432,8780.*-j ACCEPT'
MGMT='^-A INPUT .*-s 10\.2\.1\.5(/32)? .*5432,8780.*-j ACCEPT'
OURS='--comment photonvox-a1-'
args() { local r=${1#-A INPUT }; read -ra A <<<"$r"; }   # our lines hold no quotes, so plain words
live_line() { iptables -S INPUT | grep -nxF -- "$1" | head -n 1 | cut -d: -f1; }   # line in `iptables -S INPUT`; line 1 is the policy
anchor_rule() { local n; n=$(iptables -S INPUT | grep -nE "$ANCHOR|$MGMT" | tail -n 1 | cut -d: -f1); [ -n "$n" ] && echo $((n - 1)); }

persist() {   # persist add|remove: rules.v4 with every A1 line taken out, then (add) all of them put back right after the last anchor
  [ -f $F ] || { echo "STOP: no $F; nothing changed" >&2; exit 1; }
  grep -v -e "$OURS" $F > $F.a1 || true
  [ "$(grep -cE "$ANCHOR" $F.a1)" = 1 ] || { rm -f $F.a1; echo "STOP: $F does not hold exactly one 'PhotonVox from LXC 800' line (10.10.0.80, 5432,8780); nothing changed" >&2; exit 1; }
  local n; n=$(grep -nE "$ANCHOR|$MGMT" $F.a1 | tail -n 1 | cut -d: -f1)
  if [ "$1" = add ]; then { head -n "$n" $F.a1; printf '%s\n' "${RULES[@]}"; tail -n +"$((n + 1))" $F.a1; } > $F.new; else cp $F.a1 $F.new; fi
  rm -f $F.a1
  if cmp -s $F $F.new; then rm -f $F.new; echo "rules.v4: already as wanted"; return 0; fi
  iptables-restore --test < $F.new || { rm -f $F.new; echo "STOP: iptables-restore --test refused the new rules.v4; nothing changed" >&2; exit 1; }
  cp -p $F $F.bak-a1-$TS
  cat $F.new > $F; rm -f $F.new
  echo "rules.v4: rewritten (backup $F.bak-a1-$TS)"
}

check() {
  echo "policy: $(iptables -S INPUT | head -n 1)"
  echo "anchors in rules.v4: $(grep -nE "$ANCHOR|$MGMT" $F | cut -d: -f1 | tr '\n' ' ')(lines); live rule after which A1's go: $(anchor_rule || echo none)"
  local r live file
  for r in "${RULES[@]}"; do
    live=$([ -n "$(live_line "$r")" ] && echo live || echo "not live")
    file=$(grep -qxF -- "$r" $F && echo saved || echo "not saved")
    echo "  $live, $file: ${r#-A INPUT }"
  done
  echo "listening on 8782, 8443, 3478, 5349:"
  ss -H -lntup | awk '$5 ~ /:(8782|8443|3478|5349)$/ { print "  " $1 " " $5 " " $7; n++ } END { if (!n) print "  (nothing)" }' || true
}

case $CMD in
  check) check ;;
  apply)
    [ -n "$(anchor_rule || true)" ] || { echo "STOP: the live INPUT chain has no 'PhotonVox from LXC 800' accept; nothing changed" >&2; exit 1; }
    persist add
    after=$(anchor_rule) added=0
    for r in "${RULES[@]}"; do
      args "$r"
      if iptables -C INPUT "${A[@]}" 2> /dev/null; then
        after=$(( $(live_line "$r") - 1 ))
      else
        after=$((after + 1)); iptables -I INPUT "$after" "${A[@]}"; added=$((added + 1))
      fi
    done
    echo "live: $added line(s) inserted"
    check ;;
  undo)
    removed=0
    for r in "${RULES[@]}"; do
      args "$r"
      while iptables -C INPUT "${A[@]}" 2> /dev/null; do iptables -D INPUT "${A[@]}"; removed=$((removed + 1)); done
    done
    echo "live: $removed line(s) removed"
    persist remove
    check ;;
esac
REMOTE
