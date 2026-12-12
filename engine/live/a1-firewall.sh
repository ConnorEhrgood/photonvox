#!/usr/bin/env bash
# PROPOSAL for GATE A1a (docs/DEPLOY.md, "Proposed for GATE A1a"; written by A1's P12 on 2026-12-12, NEVER run): A1's firewall lines on the
# live engine (CT 600, 10.10.0.21). Runs ON CT 600 from /root/photon-changes (copied there through py, as gate-1c.sh is); each command
# needs Connor's go.
#   a1-firewall.sh check                  read only: the anchor, which A1 lines are live and which are in rules.v4 (and any photonvox-a1-*
#                                         line that is not one of them: stale), the listeners on 8782, 8443, 3478 and 5349
#   a1-firewall.sh apply [<public ip>]    stale photonvox-a1-* lines taken out, each missing line inserted live right after the anchor, and
#                                         rules.v4 rewritten with exactly these lines (backup rules.v4.bak-a1-<ts>; iptables-restore --test
#                                         must pass, or nothing is written). With <public ip> (the engine's public address, which
#                                         FreeSWITCH's autonat advertises), also the two nat lines that keep coturn's relay traffic for that
#                                         address on this host. A second run with the same arguments changes nothing. Refused (nothing
#                                         changed) while coturn is set up behind NAT (external-ip=<address> in /etc/turnserver.conf) and
#                                         <public ip> is not that address: a bare `apply`, or another address, would take away the nat
#                                         lines coturn relies on (P12 review, 2026-12-12)
#   a1-firewall.sh undo                   every photonvox-a1-* line taken out of both, found by its comment, and the *nat table in rules.v4
#                                         too when apply made it and nothing else is in it; refused while coturn runs
# The lines (comments photonvox-a1-*), the same as staging's (engine/staging/a1-firewall.sh) where staging's sources were LXC 800 and the
# runner:
#   tcp 8782 (vox-gateway's admin API)         from 10.2.1.5 on wg-mgmt only (PhotonVox on the Vultr host, as vox-agent's 8781; the mgmtnet
#                                              grant console -> tcp/8782 is the other half, Connor's, in the mgmtnet repo)
#   tcp 8443 (devices), tcp 3478 and 5349,     from anywhere: devices dial the gateway's public name, which the colo router forwards here
#     udp 3478 (TURN)
#   drop: UDP over lo to MEDIA_IP from coturn's relay ports (49152-49407) to any port outside FreeSWITCH's RTP range (switch.conf.xml;
#     16384-32768 when unset): coturn checks a peer's address and never its port (engine/coturn/install.sh refuses to install without it)
#   nat OUTPUT (with <public ip>), two lines commented photonvox-a1-turn-local that deliver to MEDIA_IP on this host the UDP for the
#     public address that coturn's relay and FreeSWITCH exchange, so it never leaves the host and the drop line sees it over lo:
#       from coturn's relay ports (any destination port: the drop line then decides), coturn's relay to FreeSWITCH's public address;
#       from FreeSWITCH's RTP range to coturn's relay ports, FreeSWITCH's media to coturn's public relayed address.
#     Nothing else the host sends to its public address is touched (SIP, media to other ports: P12 review). The relay ports, not coturn's
#     user, name coturn's packets: the lines go in before coturn is installed, when its user does not exist yet.
#     engine/coturn/install.sh --external-ip refuses to install without both. UNPROVEN on staging (no NAT there).
# The anchor is vox-agent's accept for 8781 from 10.2.1.5 (BUILD-LOG 2026-11-14, part A); A1's lines go right after it, and it must come
# before FusionPBX's `-i lo -j ACCEPT` (the drop line would see nothing after it). Never iptables-save (fail2ban's and the event guard's
# chains would be written into the file). Paths and the media address can be given in the environment (MEDIA_IP, RULES_V4, SWITCH_CONF)
# for engine/tests; on CT 600 the defaults are right (TURN_CONF too: coturn's configuration).
set -euo pipefail
MEDIA=${MEDIA_IP:-10.10.0.21}
F=${RULES_V4:-/etc/iptables/rules.v4}
S=${SWITCH_CONF:-/etc/freeswitch/autoload_configs/switch.conf.xml}
T=${TURN_CONF:-/etc/turnserver.conf}
RMIN=49152 RMAX=49407     # coturn's relay ports: engine/coturn/install.sh's MIN_PORT and MAX_PORT (a test holds them equal)
CMD=${1:-} PUB=${2:-}
ipv4() { [[ "$1" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]] && for o in "${BASH_REMATCH[@]:1}"; do [ "$o" -le 255 ] || return 1; done; }
public_ipv4() {
  ipv4 "$1" && [[ ! "$1" =~ ^(0|10|127)\. ]] && [[ ! "$1" =~ ^192\.168\. ]] && [[ ! "$1" =~ ^172\.(1[6-9]|2[0-9]|3[01])\. ]] \
    && [[ ! "$1" =~ ^100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\. ]] && [[ ! "$1" =~ ^169\.254\. ]]
}
case "$CMD $#" in
  "check 1"|"undo 1"|"apply 1") ;;
  "apply 2") public_ipv4 "$PUB" || { echo "the public address must be one public IPv4 address (not private, loopback or a wildcard)" >&2; exit 2; } ;;
  *) echo "usage: a1-firewall.sh check | apply [<public ip>] | undo" >&2; exit 2 ;;
esac
ipv4 "$MEDIA" && [ "$MEDIA" != 0.0.0.0 ] && [ "${MEDIA%%.*}" != 127 ] \
  || { echo "MEDIA_IP must be FreeSWITCH's media address (one IPv4 address, not a wildcard or loopback)" >&2; exit 2; }
TS=$(date -u +%Y%m%dT%H%M%SZ)
get() { [ -f "$S" ] && sed -n "s/^[[:space:]]*<param name=\"$1\" value=\"\([0-9]*\)\".*/\1/p" "$S" | tail -n 1 || true; }
RTP_START=$(get rtp-start-port); RTP_END=$(get rtp-end-port); RTP_START=${RTP_START:-16384}; RTP_END=${RTP_END:-32768}
[ "$RMAX" -lt "$RTP_START" ] || [ "$RMIN" -gt "$RTP_END" ] \
  || { echo "STOP: coturn's relay ports $RMIN-$RMAX overlap FreeSWITCH's RTP range $RTP_START-$RTP_END; nothing changed" >&2; exit 1; }
# Written exactly as `iptables -S` prints them, so a live line and its rules.v4 line are the same text.
RULES=(
  "-A INPUT -s 10.2.1.5/32 -i wg-mgmt -p tcp -m tcp --dport 8782 -m comment --comment photonvox-a1-gateway-admin -j ACCEPT"
  "-A INPUT -p tcp -m tcp --dport 8443 -m comment --comment photonvox-a1-devices -j ACCEPT"
  "-A INPUT -p tcp -m multiport --dports 3478,5349 -m comment --comment photonvox-a1-turn -j ACCEPT"
  "-A INPUT -p udp -m udp --dport 3478 -m comment --comment photonvox-a1-turn -j ACCEPT"
  "-A INPUT -d $MEDIA/32 -i lo -p udp -m udp --sport $RMIN:$RMAX ! --dport $RTP_START:$RTP_END -m comment --comment photonvox-a1-turn-relay -j DROP"
)
RELAY=${RULES[4]}
nat_lines() {   # nat_lines <public ip>: the two nat OUTPUT lines for it, as `iptables -t nat -S` prints them
  printf '%s\n' "-A OUTPUT -d $1/32 -p udp -m udp --sport $RMIN:$RMAX -m comment --comment photonvox-a1-turn-local -j DNAT --to-destination $MEDIA" \
    "-A OUTPUT -d $1/32 -p udp -m udp --sport $RTP_START:$RTP_END --dport $RMIN:$RMAX -m comment --comment photonvox-a1-turn-local -j DNAT --to-destination $MEDIA"
}
NAT_LINES=()
[ -z "$PUB" ] || mapfile -t NAT_LINES < <(nat_lines "$PUB")
# A *nat table this script adds to rules.v4 (CT 600 has none) carries this line, so undo takes the table away again once it is empty and
# boot's iptables-restore never flushes a nat table it did not touch before.
NAT_MARK='# photonvox-a1: this *nat table was made by a1-firewall.sh apply; it goes with its last line'
# coturn behind NAT (engine/coturn/install.sh --external-ip): the public address it reports, which the nat lines must keep serving.
EXTERNAL=$( [ -f "$T" ] && sed -n 's/^[[:space:]]*external-ip=\([^/[:space:]]*\).*/\1/p' "$T" | tail -n 1 || true)
ANCHOR='^-A INPUT .*10\.2\.1\.5(/32)?.*8781.*-j ACCEPT'
LO='-A INPUT -i lo -j ACCEPT'
OURS='--comment photonvox-a1-'
args() { local r=${1#-A INPUT }; r=${r#-A OUTPUT }; read -ra A <<<"$r"; }   # our lines hold no quotes, so plain words
live_line() { iptables -S INPUT | grep -nxF -- "$1" | head -n 1 | cut -d: -f1; }   # line in `iptables -S INPUT`; line 1 is the policy
anchor_rule() { local n; n=$(iptables -S INPUT | grep -nE "$ANCHOR" | tail -n 1 | cut -d: -f1); [ -n "$n" ] && echo $((n - 1)); }
lo_rule() { local n; n=$(live_line "$LO"); [ -n "$n" ] && echo $((n - 1)); }
ours() { local r; for r in "${RULES[@]}"; do [ "$r" = "$1" ] && return 0; done; return 1; }
wanted_nat() { local r; for r in "${NAT_LINES[@]}"; do [ "$r" = "$1" ] && return 0; done; return 1; }
live_ours() { iptables -S INPUT | grep -F -- "$OURS" || true; }
live_nat() { iptables -t nat -S OUTPUT 2> /dev/null | grep -F -- "$OURS" || true; }

persist() {   # persist add|remove: rules.v4 with every A1 line taken out (and a *nat table of ours left empty), then (add) the INPUT
              # lines put back right after the anchor and the nat lines (when given) into the *nat table, which is made when the file has none
  [ -f "$F" ] || { echo "STOP: no $F; nothing changed" >&2; exit 1; }
  grep -v -e "$OURS" "$F" | awk -v mark="$NAT_MARK" '
    /^\*nat$/ { buf = $0 "\n"; t = 1; ours = 0; other = 0; next }
    t { buf = buf $0 "\n"
        if ($0 == mark) ours = 1; else if ($0 ~ /^-[AI] /) other = 1
        if ($0 == "COMMIT") { if (!ours || other) printf "%s", buf; t = 0 }
        next }
    { print }
    END { if (t) printf "%s", buf }' > "$F.a1" || true
  [ "$(grep -cE "$ANCHOR" "$F.a1")" = 1 ] || { rm -f "$F.a1"; echo "STOP: $F does not hold exactly one accept for 8781 from 10.2.1.5 (vox-agent's); nothing changed" >&2; exit 1; }
  local n lo; n=$(grep -nE "$ANCHOR" "$F.a1" | cut -d: -f1); lo=$(grep -nxF -- "$LO" "$F.a1" | head -n 1 | cut -d: -f1 || true)
  [ "$1" != add ] || [ -z "$lo" ] || [ "$n" -lt "$lo" ] \
    || { rm -f "$F.a1"; echo "STOP: in $F the anchor comes after '$LO', so the relay drop line would come too late; nothing changed" >&2; exit 1; }
  if [ "$1" = add ]; then
    { head -n "$n" "$F.a1"; printf '%s\n' "${RULES[@]}"; tail -n +"$((n + 1))" "$F.a1"; } > "$F.in"
    if [ ${#NAT_LINES[@]} -gt 0 ] && grep -qx '\*nat' "$F.in"; then
      # Into the existing *nat table, just before its COMMIT.
      awk -v lines="$(printf '%s\n' "${NAT_LINES[@]}")" '/^\*nat$/ { t = 1 } t && /^COMMIT$/ { print lines; t = 0 } { print }' "$F.in" > "$F.new"
    elif [ ${#NAT_LINES[@]} -gt 0 ]; then
      { cat "$F.in"; printf '%s\n' '*nat' "$NAT_MARK" ':PREROUTING ACCEPT [0:0]' ':INPUT ACCEPT [0:0]' ':OUTPUT ACCEPT [0:0]' \
          ':POSTROUTING ACCEPT [0:0]' "${NAT_LINES[@]}" COMMIT; } > "$F.new"
    else
      cp "$F.in" "$F.new"
    fi
    rm -f "$F.in"
  else
    cp "$F.a1" "$F.new"
  fi
  rm -f "$F.a1"
  if cmp -s "$F" "$F.new"; then rm -f "$F.new"; echo "rules.v4: already as wanted"; return 0; fi
  iptables-restore --test < "$F.new" || { rm -f "$F.new"; echo "STOP: iptables-restore --test refused the new rules.v4; nothing changed" >&2; exit 1; }
  cp -p "$F" "$F.bak-a1-$TS"
  cat "$F.new" > "$F"; rm -f "$F.new"
  echo "rules.v4: rewritten (backup $F.bak-a1-$TS)"
}

check() {
  echo "policy: $(iptables -S INPUT | head -n 1)"
  echo "anchor in rules.v4: line $(grep -nE "$ANCHOR" "$F" | cut -d: -f1 | tr '\n' ' '); live rule after which A1's go: $(anchor_rule || echo none)"
  local r live file
  for r in "${RULES[@]}"; do
    live=$([ -n "$(live_line "$r")" ] && echo live || echo "not live")
    file=$(grep -qxF -- "$r" "$F" && echo saved || echo "not saved")
    echo "  $live, $file: ${r#-A INPUT }"
  done
  while IFS= read -r r; do ours "$r" || echo "  stale, live: ${r#-A INPUT }"; done < <(live_ours)
  while IFS= read -r r; do echo "  nat, live: ${r#-A OUTPUT }"; done < <(live_nat)
  while IFS= read -r r; do case $r in "-A OUTPUT "*) echo "  nat, saved: ${r#-A OUTPUT }" ;; *) ours "$r" || echo "  stale, saved: ${r#-A INPUT }" ;; esac
  done < <(grep -F -- "$OURS" "$F" || true)
  if [ -n "$EXTERNAL" ]; then
    local want got=0
    while IFS= read -r want; do
      if [ -n "$(iptables -t nat -S OUTPUT 2> /dev/null | grep -xF -- "$want")" ] && grep -qxF -- "$want" "$F"; then got=$((got + 1)); fi
    done < <(nat_lines "$EXTERNAL")
    echo "coturn behind NAT (external-ip=$EXTERNAL in $T): $got of its 2 nat lines live and saved$([ $got = 2 ] || echo ' (STOP: apply '"$EXTERNAL"')')"
  else
    echo "coturn: no external-ip in $T (no nat line needed)"
  fi
  local relay lo; relay=$(live_line "$RELAY" || true); lo=$(live_line "$LO" || true)
  if [ -n "$relay" ]; then
    [ -z "$lo" ] || [ "$relay" -lt "$lo" ] && echo "relay drop line: live, before '$LO'" || echo "relay drop line: live but AFTER '$LO' (it does nothing there)"
  fi
  echo "listening on 8782, 8443, 3478, 5349:"
  ss -H -lntup | awk '$5 ~ /:(8782|8443|3478|5349)$/ { print "  " $1 " " $5 " " $7; n++ } END { if (!n) print "  (nothing)" }' || true
}

case $CMD in
  check) check ;;
  apply)
    [ -z "$EXTERNAL" ] || [ "$PUB" = "$EXTERNAL" ] || {
      echo "STOP: coturn is set up behind NAT (external-ip=$EXTERNAL in $T), and its nat lines for $EXTERNAL must stay while it is:" \
        "give \`a1-firewall.sh apply $EXTERNAL\` (a new address only after coturn is installed again with it); nothing changed" >&2; exit 1; }
    a=$(anchor_rule || true) lo=$(lo_rule || true)
    [ -n "$a" ] || { echo "STOP: the live INPUT chain has no accept for 8781 from 10.2.1.5 (vox-agent's); nothing changed" >&2; exit 1; }
    [ -z "$lo" ] || [ "$a" -lt "$lo" ] \
      || { echo "STOP: in the live INPUT chain the anchor comes after '$LO', so the relay drop line would come too late; nothing changed" >&2; exit 1; }
    persist add
    while IFS= read -r r; do
      ours "$r" && continue
      args "$r"; iptables -D INPUT "${A[@]}"; echo "live: stale line removed: ${r#-A INPUT }"
    done < <(live_ours)
    while IFS= read -r r; do
      wanted_nat "$r" && continue
      args "$r"; iptables -t nat -D OUTPUT "${A[@]}"; echo "live: stale nat line removed: ${r#-A OUTPUT }"
    done < <(live_nat)
    a=$(anchor_rule) lo=$(lo_rule || true)
    for r in "${RULES[@]}"; do     # a line live but out of place (before the anchor, or after the lo accept) is taken out, to go back below
      misplaced=0
      while IFS=: read -r n _; do
        n=$((n - 1)); [ "$n" -gt "$a" ] && { [ -z "$lo" ] || [ "$n" -lt "$lo" ]; } || misplaced=1
      done < <(iptables -S INPUT | grep -nxF -- "$r" || true)
      [ $misplaced = 1 ] || continue
      args "$r"
      while iptables -C INPUT "${A[@]}" 2> /dev/null; do iptables -D INPUT "${A[@]}"; done
      echo "live: out of place, taken out to go back after the anchor: ${r#-A INPUT }"
      a=$(anchor_rule) lo=$(lo_rule || true)
    done
    after=$(anchor_rule) added=0
    for r in "${RULES[@]}"; do
      args "$r"
      if iptables -C INPUT "${A[@]}" 2> /dev/null; then
        after=$(( $(live_line "$r") - 1 ))
      else
        after=$((after + 1)); iptables -I INPUT "$after" "${A[@]}"; added=$((added + 1))
      fi
    done
    for r in "${NAT_LINES[@]}"; do
      args "$r"
      iptables -t nat -C OUTPUT "${A[@]}" 2> /dev/null || { iptables -t nat -A OUTPUT "${A[@]}"; added=$((added + 1)); }
    done
    echo "live: $added line(s) inserted"
    check ;;
  undo)
    [ "$(systemctl is-active coturn 2> /dev/null || true)" != active ] \
      || { echo "STOP: coturn runs, and its relay drop line must stay while it does: systemctl disable --now coturn first; nothing changed" >&2; exit 1; }
    removed=0
    while IFS= read -r r; do args "$r"; iptables -D INPUT "${A[@]}"; removed=$((removed + 1)); done < <(live_ours)
    while IFS= read -r r; do args "$r"; iptables -t nat -D OUTPUT "${A[@]}"; removed=$((removed + 1)); done < <(live_nat)
    echo "live: $removed line(s) removed"
    persist remove
    check ;;
esac
