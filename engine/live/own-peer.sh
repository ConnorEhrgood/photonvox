#!/usr/bin/env bash
# PhotonVox's own management address on an engine (audit NET-1; mgmtnet, docs/PRODUCT-IDENTITIES.md and docs/GO-LIVE-PRODUCT-IDENTITIES.md).
# Until now every product on the Vultr host reached an engine as 10.2.1.5. PhotonVox gets 10.2.1.6 (its own WireGuard peer, `vox-host`). This lets
# the new address in BESIDE the old one, so the change on the host can be made, and taken back, at any time. Runs ON the engine, from
# /root/photon-changes, each command with Connor's go. NOT RUN ANYWHERE YET.
#   own-peer.sh check                 read only: what 10.2.1.5 and 10.2.1.6 may do now, in the firewall (live and saved) and in pg_hba.conf
#   own-peer.sh apply <ports>         one firewall line and, under each of PhotonVox's pg_hba lines for 10.2.1.5, the same line for 10.2.1.6.
#                                     <ports>: live-a (CT 600) 5432,8781,8782     staging (CT 610) 5432,8780
#                                     Backups beside the files (.bak-own-peer-<time>). A second run changes nothing. No restart, no call is touched
#   own-peer.sh undo                  takes exactly those lines out again
#   own-peer.sh retire                a week later: PhotonVox's database logins are refused from 10.2.1.5 (its pg_hba lines for it go). Not without
#                                     the lines for 10.2.1.6, and not while nothing comes from there. Undo of this one: the backup of pg_hba.conf it names
# The firewall lines for 10.2.1.5 on 8781 and 8782 stay: a1-firewall.sh finds its place by them, and the hub refuses that way once PhotonConsole's
# grants for them are gone. gate-1c.sh and gate-rw.sh `undo` remove the new pg_hba lines too (they remove every line of their role).
set -euo pipefail
OLD=10.2.1.5 NEW=10.2.1.6 NOTE=photonvox-own-peer
F=${RULES_V4:-/etc/iptables/rules.v4}
CMD=${1:-} PORTS=${2:-}
case "$CMD $#" in
  "check 1"|"undo 1"|"retire 1") ;;
  "apply 2") [[ "$PORTS" =~ ^[0-9]{2,5}(,[0-9]{2,5}){1,5}$ ]] || { echo "ports like 5432,8781,8782" >&2; exit 2; } ;;
  *) echo "usage: own-peer.sh check | apply <ports> | undo | retire" >&2; exit 2 ;;
esac
stop() { echo "STOP: $*" >&2; exit 1; }
pg() { ( cd / && runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 "$@" ); }
HBA=$(pg -c 'show hba_file')
TS=$(date -u +%Y%m%dT%H%M%SZ)
# Written as `iptables -S` prints it, so the live line and the saved one are the same text.
LINE="-A INPUT -s $NEW/32 -i wg-mgmt -p tcp -m multiport --dports $PORTS -m comment --comment $NOTE -j ACCEPT"
OLD_RULE="^-A INPUT -s ${OLD//./\\.}/32 -i wg-mgmt .*-j ACCEPT\$"
OLD_HBA="^[[:space:]]*host[[:space:]]+[^[:space:]]+[[:space:]]+photonvox[a-z_]*[[:space:]]+${OLD//./\\.}/32[[:space:]]"
NEW_HBA="^[[:space:]]*host[[:space:]]+[^[:space:]]+[[:space:]]+photonvox[a-z_]*[[:space:]]+${NEW//./\\.}/32[[:space:]]"
live() { iptables -S INPUT | grep -F -- "--comment $NOTE " || true; }
packets() { iptables -v -S INPUT | sed -nE "s/.* --comment $NOTE .*-c ([0-9]+) [0-9]+.*/\1/p" | head -n 1; }     # that came by our firewall line so far

swap() {   # swap <file> <new file>: the new text into the file (same owner and mode), the old one beside it
  if cmp -s "$1" "$2"; then rm -f "$2"; return 0; fi
  cp -p "$1" "$1.bak-own-peer-$TS"; cat "$2" > "$1"; rm -f "$2"
  echo "$1: rewritten (backup $1.bak-own-peer-$TS)"
}
reload() {   # pg_hba.conf is read again; a line Postgres cannot read would keep ALL of the old rules, so it is put back
  pg -c 'select pg_reload_conf()' > /dev/null; sleep 1
  [ "$(pg -c 'select count(*) from pg_hba_file_rules where error is not null')" = 0 ] || {
    [ ! -e "$HBA.bak-own-peer-$TS" ] || cat "$HBA.bak-own-peer-$TS" > "$HBA"
    pg -c 'select pg_reload_conf()' > /dev/null; stop "Postgres could not read the new pg_hba.conf; the old one is back"; }
}
save_rules() {   # save_rules <new rules.v4>: only what iptables-restore accepts
  iptables-restore --test < "$1" || { rm -f "$1"; stop "iptables-restore --test refused the new $F; it was not written"; }
  swap "$F" "$1"
}
check() {
  local a
  for a in "$OLD" "$NEW"; do
    echo "$a, firewall live:"; iptables -S INPUT | grep -F -- "-s $a/32" | sed 's/^/  /' || echo "  (nothing)"
    echo "$a, firewall saved:"; grep -F -- "-s $a/32" "$F" | sed 's/^/  /' || echo "  (nothing)"
    echo "$a, database logins:"; pg -c "select '  ' || array_to_string(user_name, ',') || coalesce(' ERROR ' || error, '') from pg_hba_file_rules where address = '$a' order by 1" | grep . || echo "  (nothing)"
  done
}

case $CMD in
  check) check ;;
  apply)
    # Everything it leans on is looked at before anything changes.
    [ "$(iptables -S INPUT | grep -cE -- "$OLD_RULE")" -ge 1 ] || stop "the live firewall has no line for $OLD on wg-mgmt: is this an engine PhotonVox uses? Nothing changed"
    [ "$(grep -cE -- "$OLD_RULE" "$F")" -ge 1 ] || stop "$F has no line for $OLD on wg-mgmt; nothing changed"
    grep -qE "$OLD_HBA" "$HBA" || stop "$HBA has no line for a photonvox login from $OLD; nothing changed"
    old=$(live); [ -z "$old" ] || [ "$old" = "$LINE" ] || stop "there is another $NOTE line already ('undo' first): $old"
    # The database first: a line for an address nobody has yet lets nobody in.
    awk -v old="$OLD_HBA" -v new="$NEW_HBA" -v o="$OLD/32" -v n="$NEW/32" '
      { print } $0 ~ old { l = $0; i = index(l, o); l = substr(l, 1, i - 1) n substr(l, i + length(o)); if (!(l in have)) print l }
      ' <(grep -vE "$NEW_HBA" "$HBA") > "$HBA.new"
    swap "$HBA" "$HBA.new"; reload
    # Then the firewall: right before the first line for 10.2.1.5, live and in the file.
    grep -vF -- "--comment $NOTE " "$F" | awk -v re="$OLD_RULE" -v line="$LINE" '!done && $0 ~ re { print line; done = 1 } { print }' > "$F.new"
    save_rules "$F.new"
    if [ -z "$old" ]; then
      n=$(iptables -S INPUT | grep '^-A' | grep -nE -- "$OLD_RULE" | head -n 1 | cut -d: -f1)
      read -ra words <<< "${LINE#-A INPUT }"; iptables -I INPUT "$n" "${words[@]}"; echo "live: line added at $n"
    fi
    check ;;
  undo)
    ! grep -qE "$NEW_HBA" "$HBA" || grep -qE "$OLD_HBA" "$HBA" \
      || stop "PhotonVox may log in from $NEW only ('retire' ran), so this would shut it out. First put back the pg_hba.conf that 'retire' kept; nothing changed"
    while IFS= read -r l; do
      [ -n "$l" ] || continue
      read -ra words <<< "${l#-A INPUT }"; iptables -D INPUT "${words[@]}"; echo "live: taken out"
    done < <(live)
    grep -vF -- "--comment $NOTE " "$F" > "$F.new"; save_rules "$F.new"
    grep -vE "$NEW_HBA" "$HBA" > "$HBA.new"; swap "$HBA" "$HBA.new"; reload
    check ;;
  retire)
    [ -n "$(live)" ] && [ "$(grep -cE "$NEW_HBA" "$HBA")" -ge "$(grep -cE "$OLD_HBA" "$HBA")" ] || stop "$NEW is not let in everywhere yet ('apply' first); nothing changed"
    used=$(pg -c "select count(*) from pg_stat_activity where client_addr = '$OLD' and usename like 'photonvox%'")
    [ "$used" = 0 ] || stop "PhotonVox is logged in from $OLD right now ($used): it does not use its own address yet; nothing changed"
    # PhotonVox logs in anew for every look and is gone again, so nobody being there right now proves little. That packets come from the new address does.
    before=$(packets); now=$before; echo "waiting for something from $NEW (up to 90 seconds) ..."
    for _ in $(seq 45); do [ "${now:-0}" -gt "${before:-0}" ] && break; sleep 2; now=$(packets); done
    [ "${now:-0}" -gt "${before:-0}" ] || stop "nothing came from $NEW in 90 seconds: PhotonVox does not use its own address. Nothing changed"
    grep -vE "$OLD_HBA" "$HBA" > "$HBA.new"; swap "$HBA" "$HBA.new"; reload
    check ;;
esac
