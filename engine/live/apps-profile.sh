#!/usr/bin/env bash
# PROPOSAL for GATE A1a (docs/DEPLOY.md, "Proposed for GATE A1a"; written by A1's P12 on 2026-12-12, NEVER run): the `apps` sofia profile
# on the live engine (CT 600). Runs ON CT 600 from /root/photon-changes, with engine/apps_profile.py and engine/apps-profile.sql.tmpl copied
# beside it (DEPLOY.md's copy step); each command needs Connor's go. It is engine/staging/apps-profile.sh (proven on CT 610 in L1, 2026-12-12)
# run on the engine itself, with the production render and without any restart:
#   apps-profile.sh check     read only: the render as a diff against internal's settings (password-like values masked when read), the
#                             event guard's list, the two ports, what internal advertises for media; the SQL saved as apps-profile.sql here
#   apps-profile.sh apply     the rows (one transaction that stops unless internal is as it was read), FusionPBX's sofia cache cleared,
#                             reloadxml, `sofia profile apps start`, then verify. Rows that differ from the render stop it before anything
#                             starts (undo first); nothing starts unless the rows pass verify's database checks. If the profile does not
#                             come up it STOPS: the fix is a FreeSWITCH restart in a window Connor names (every call on the engine drops),
#                             which this script never runs; it prints the commands.
#   apps-profile.sh verify    read only: the rows, the running profile, its sockets
#   apps-profile.sh undo      `sofia profile apps stop` (app registrations and app calls end), then the rows and the event guard's list
# The production render differs from staging's in one setting: apply-candidate-acl is wan.auto (FreeSWITCH takes only public ICE
# candidates; devices always gather a STUN or TURN one, SPIKES §2a). Everything else is internal's settings minus every apply-* ACL and every
# listener setting, plus A1-PLAN §12.1's overrides (SIP 127.0.0.1:5190, WS 127.0.0.1:5191, Opus first, digest on everything,
# confirm-blind-transfer). Never `sofia profile … restart` and never anything on internal (SPIKES §2a: a profile restart hung an engine).
# Backups of what apply and undo change: apps-profile.bak-a1-<ts>.json here (mode 600). CACHE_DIR and WAIT (seconds the profile gets to come
# up, default 20) may be given in the environment (engine/tests).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
CACHE_DIR="${CACHE_DIR:-/var/cache/fusionpbx}"
WAIT="${WAIT:-20}"
TARGET=production
CMD=${1:-}
[ $# = 1 ] && [[ "$CMD" =~ ^(check|apply|verify|undo)$ ]] || { echo "usage: apps-profile.sh check|apply|verify|undo" >&2; exit 2; }
[[ "$WAIT" =~ ^[0-9]+$ ]] || { echo "WAIT must be a number of seconds" >&2; exit 2; }
[ -f "$HERE/apps_profile.py" ] && [ -f "$HERE/apps-profile.sql.tmpl" ] \
  || { echo "apps_profile.py and apps-profile.sql.tmpl must be beside this script (docs/DEPLOY.md's copy step)" >&2; exit 2; }
psql_() { ( cd / && runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 ); }
ap() { python3 "$HERE/apps_profile.py" "$@"; }
TS=$(date -u +%Y%m%dT%H%M%SZ)

# FreeSWITCH's own hostname: what FusionPBX's sofia.conf.lua matches sip_profile_hostname against and names its cache file after.
H=$(fs_cli -x hostname | tr -d '\r' | head -n 1)
ap read-sql --hostname "$H" > /dev/null || exit 2
CACHE="$CACHE_DIR/$H.configuration.sofia.conf"
state() { ap read-sql --hostname "$H" | psql_; }
field() { python3 -c "import json, sys; v = json.load(sys.stdin)[sys.argv[1]]; print(len(v) if isinstance(v, list) else v)" "$1"; }
running() { fs_cli -x 'sofia status' | grep -E "^[[:space:]]*$1[[:space:]]+profile[[:space:]].*RUNNING" > /dev/null; }
count() { fs_cli -x "show $1 count" | grep -oE '[0-9]+ total' | head -n 1 | cut -d' ' -f1; }
on_ports() { ss -H -lntup | awk '$5 ~ /:(5190|5191)$/'; }
backup() { (umask 077; printf '%s\n' "$1" > "$HERE/apps-profile.bak-a1-$TS.json"); echo "backup: $HERE/apps-profile.bak-a1-$TS.json"; }
wait_for() {   # wait_for <profile> up|down
  local i
  for ((i = 0; i <= WAIT; i++)); do
    if running "$1"; then [ "$2" = up ] && return 0; else [ "$2" = down ] && return 0; fi
    [ "$i" = "$WAIT" ] || sleep 1
  done
  return 1
}

verify() {
  local bad=0
  state | ap verify-db --target $TARGET || bad=1
  { echo "== sofia status"; fs_cli -x 'sofia status'
    echo "== sofia status profile apps"; fs_cli -x 'sofia status profile apps'
    echo "== global_getvar xml_disable_dtd"; fs_cli -x 'global_getvar xml_disable_dtd'; echo
    echo "== ss"; ss -H -lntup; } | ap verify-fs || bad=1
  return $bad
}

case "$CMD" in
  check)
    S=$(state)
    printf '%s\n' "$S" | ap diff --target $TARGET
    if printf '%s\n' "$S" | ap render --target $TARGET > "$HERE/apps-profile.sql.new"; then
      mv "$HERE/apps-profile.sql.new" "$HERE/apps-profile.sql"
      echo "rendered SQL: $HERE/apps-profile.sql"
    else
      rm -f "$HERE/apps-profile.sql.new"
    fi
    if [ "$(printf '%s\n' "$S" | field apps_profiles)" != 0 ]; then
      if d=$(printf '%s\n' "$S" | ap same --target $TARGET); then echo "apps profile: already in the database, as rendered"
      else echo "apps profile: in the database and DIFFERENT from the render (apply would stop; undo first):"; printf '%s\n' "$d"; fi
      running apps && echo "apps profile: running" || echo "apps profile: not running"
    fi
    ports=$(on_ports)
    [ -z "$ports" ] && echo "ports 5190 and 5191: free" || { echo "ports 5190 and 5191 in use:"; sed 's/^/  /' <<<"$ports"; }
    echo "media: the apps profile advertises what internal does (rtp-ip and ext-rtp-ip are cloned; behind CT 600's NAT, EXT-RTP-IP is the" \
      "public address devices must reach):"
    fs_cli -x 'sofia status profile internal' | grep -iE '^(RTP-IP|EXT-RTP-IP|SIP-IP|EXT-SIP-IP)[[:space:]]' | sed 's/^/  /' || true
    echo "registrations $(count registrations), calls $(count calls) on the engine now"
    ;;
  apply)
    S=$(state)
    regs=$(count registrations) calls=$(count calls)
    if [ "$(printf '%s\n' "$S" | field apps_profiles)" != 0 ]; then
      d=$(printf '%s\n' "$S" | ap same --target $TARGET) \
        || { printf '%s\n' "$d" >&2; echo "STOP: an apps profile is in the database and differs from the render (above): undo first; nothing changed or started" >&2; exit 1; }
      echo "the apps rows are already there, as rendered: not written again"
    else
      [ -z "$(on_ports)" ] || { echo "STOP: something listens on 5190 or 5191 (check lists it); nothing changed" >&2; exit 1; }
      SQL=$(printf '%s\n' "$S" | ap render --target $TARGET)
      backup "$S"
      printf '%s\n' "$SQL" | psql_ > /dev/null
      echo "written: the apps profile ($(grep -c "'as internal', now())" <<<"$SQL") settings as internal, the rest PhotonVox A1's) and" \
        "the event guard's allow for 127.0.0.1/32 (photonvox-local, applied by no profile)"
    fi
    if running apps; then
      echo "the apps profile is already running"
    else
      v=$(state | ap verify-db --target $TARGET) \
        || { grep '^FAIL' <<<"$v" >&2; echo "STOP: the apps rows fail the checks above: nothing started" >&2; exit 1; }
      rm -f "$CACHE"
      fs_cli -x reloadxml > /dev/null
      fs_cli -x 'sofia profile apps start' | sed 's/^/fs_cli: /'
      if wait_for apps up; then
        echo "the apps profile started without a FreeSWITCH restart"
      else
        echo "STOP: the apps profile did not start. The rows are written and the cache is clear. The fix is a FreeSWITCH restart in a" \
          "window Connor names (every call on the engine drops, HUEPC's included): rm -f $CACHE && systemctl restart freeswitch, then" \
          "apps-profile.sh verify. Never 'sofia profile … restart'. To take the rows back instead: apps-profile.sh undo" >&2
        exit 1
      fi
    fi
    bad=0
    verify || bad=1
    after=$(count registrations)
    if [ "${after:-0}" -ge "${regs:-0}" ]; then echo "ok    registrations not fewer than before ($regs -> $after)"
    else echo "FAIL  registrations fell ($regs -> $after): look at internal now"; bad=1; fi
    echo "      calls: $calls before, $(count calls) after"
    exit $bad
    ;;
  verify) verify ;;
  undo)
    S=$(state)
    backup "$S"
    if running apps; then
      echo "stopping the apps profile: its registrations and calls end ($(fs_cli -x 'sofia status profile apps' | grep -E '^REGISTRATIONS' | tr -s ' \t' ' ' || true))"
      fs_cli -x 'sofia profile apps stop' | sed 's/^/fs_cli: /'
      wait_for apps down || { echo "STOP: the apps profile is still running; its rows and the event guard's allow are kept" >&2; exit 1; }
    fi
    psql_ > /dev/null <<'SQL'
begin;
delete from v_sip_profile_settings where sip_profile_uuid in (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'apps');
delete from v_sip_profile_domains where sip_profile_uuid in (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'apps');
delete from v_sip_profiles where sip_profile_name = 'apps';
delete from v_access_control_nodes where access_control_uuid in (select access_control_uuid from v_access_controls where access_control_name = 'photonvox-local');
delete from v_access_controls where access_control_name = 'photonvox-local';
commit;
SQL
    rm -f "$CACHE"
    S=$(state)
    echo "removed: apps profiles left $(printf '%s\n' "$S" | field apps_profiles), photonvox-local rows left $(printf '%s\n' "$S" | field guard)"
    ;;
esac
