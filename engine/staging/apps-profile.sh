#!/usr/bin/env bash
# The `apps` sofia profile on staging (docs/A1-PLAN.md §12.1), run by the lead from the runner over the staging key (as postgres for SQL).
#   engine/staging/apps-profile.sh check              read only: the rendered profile as a diff against internal's settings, the event guard's
#                                                     list, the two ports, the media addresses internal advertises; the rendered SQL is saved
#                                                     in engine/staging/.state/apps-profile.sql for review
#   engine/staging/apps-profile.sh apply [--restart]  the rows (engine/apps-profile.sql.tmpl, one transaction that stops unless internal is as
#                                                     it was read), FusionPBX's sofia cache cleared, reloadxml, `sofia profile apps start`,
#                                                     then verify. If the profile does not come up it stops and says so; with --restart it then
#                                                     restarts FreeSWITCH, which drops every call on the engine (the production demo's too).
#                                                     A rerun is safe: rows already there as rendered are not written again. Rows that differ
#                                                     from the render in any way (settings, the profile row being enabled and FreeSWITCH's
#                                                     hostname, the domain row, the event guard's list) stop it, named, before anything starts:
#                                                     undo first. Nothing is started or restarted unless the rows pass verify's database checks.
#   engine/staging/apps-profile.sh verify             read only: the rows, the running profile, its sockets
#   engine/staging/apps-profile.sh undo               `sofia profile apps stop`, then the profile's rows and the event guard's list removed
# Never `sofia profile … restart` and never anything on internal (SPIKES §2a: a profile restart hung the engine). Backups of what apply and
# undo change: /root/photonvox-a1/apps-profile.bak-a1-<ts>.json on the engine (password-like settings are masked when read). Run
# scripts/staging-check.sh before and after (A1-PLAN §4). WAIT (seconds, default 20) is how long the profile gets to come up; STATE_DIR
# (default engine/staging/.state, git-ignored) is where check leaves the rendered SQL.
set -euo pipefail
cd "$(dirname "$0")/../.."
STAGING="${STAGING:-root@10.10.0.60}"
KEY="${KEY:-$HOME/.ssh/vox_staging}"
WAIT="${WAIT:-20}"
STATE_DIR="${STATE_DIR:-engine/staging/.state}"
TARGET=staging
CMD=${1:-} RESTART=0
case "${2:-}" in --restart) [ "$CMD" = apply ] || { echo "--restart goes with apply only" >&2; exit 2; }; RESTART=1 ;; "") ;; *) echo "unknown option $2" >&2; exit 2 ;; esac
[ $# -le 2 ] && [[ "$CMD" =~ ^(check|apply|verify|undo)$ ]] || { echo "usage: apps-profile.sh check|apply [--restart]|verify|undo" >&2; exit 2; }
[[ "$WAIT" =~ ^[0-9]+$ ]] || { echo "WAIT must be a number of seconds" >&2; exit 2; }
on() { ssh -i "$KEY" -o ConnectTimeout=10 "$STAGING" "$1"; }
PSQL="cd / && sudo -u postgres psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1"
ap() { python3 engine/apps_profile.py "$@"; }
TS=$(date -u +%Y%m%dT%H%M%SZ)
B=/root/photonvox-a1

# FreeSWITCH's own hostname: what FusionPBX's sofia.conf.lua matches sip_profile_hostname against and names its cache file after.
H=$(on "fs_cli -x hostname" | tr -d '\r' | head -n 1)
ap read-sql --hostname "$H" > /dev/null || exit 2
CACHE="/var/cache/fusionpbx/$H.configuration.sofia.conf"
state() { ap read-sql --hostname "$H" | on "$PSQL"; }
field() { python3 -c "import json, sys; v = json.load(sys.stdin)[sys.argv[1]]; print(len(v) if isinstance(v, list) else v)" "$1"; }
running() { on "fs_cli -x 'sofia status'" | grep -E "^[[:space:]]*$1[[:space:]]+profile[[:space:]].*RUNNING" > /dev/null; }   # grep reads it all: no SIGPIPE under pipefail
count() { on "fs_cli -x 'show $1 count'" | grep -oE '[0-9]+ total' | head -n 1 | cut -d' ' -f1; }
on_ports() { on "ss -H -lntup" | awk '$5 ~ /:(5190|5191)$/'; }
backup() { printf '%s\n' "$1" | on "umask 077; mkdir -p $B && cat > $B/apps-profile.bak-a1-$TS.json"; echo "backup: $B/apps-profile.bak-a1-$TS.json on the engine"; }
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
  { echo "== sofia status"; on "fs_cli -x 'sofia status'"
    echo "== sofia status profile apps"; on "fs_cli -x 'sofia status profile apps'"
    echo "== global_getvar xml_disable_dtd"; on "fs_cli -x 'global_getvar xml_disable_dtd'"; echo
    echo "== ss"; on "ss -H -lntup"; } | ap verify-fs || bad=1
  return $bad
}

case "$CMD" in
  check)
    S=$(state)
    printf '%s\n' "$S" | ap diff --target $TARGET
    mkdir -p "$STATE_DIR"
    if printf '%s\n' "$S" | ap render --target $TARGET > "$STATE_DIR/apps-profile.sql.new"; then
      mv "$STATE_DIR/apps-profile.sql.new" "$STATE_DIR/apps-profile.sql"
      echo "rendered SQL: $STATE_DIR/apps-profile.sql"
    else
      rm -f "$STATE_DIR/apps-profile.sql.new"
    fi
    if [ "$(printf '%s\n' "$S" | field apps_profiles)" != 0 ]; then
      if d=$(printf '%s\n' "$S" | ap same --target $TARGET); then echo "apps profile: already in the database, as rendered"
      else echo "apps profile: in the database and DIFFERENT from the render (apply would stop; undo first):"; printf '%s\n' "$d"; fi
      running apps && echo "apps profile: running" || echo "apps profile: not running"
    fi
    ports=$(on_ports)
    [ -z "$ports" ] && echo "ports 5190 and 5191: free" || { echo "ports 5190 and 5191 in use:"; sed 's/^/  /' <<<"$ports"; }
    echo "media: the apps profile advertises what internal does (rtp-ip and ext-rtp-ip are cloned; a client on 127.0.0.1 is outside" \
      "localnet.auto, so FreeSWITCH's SDP to the gateway carries EXT-RTP-IP):"
    on "fs_cli -x 'sofia status profile internal'" | grep -iE '^(RTP-IP|EXT-RTP-IP|SIP-IP|EXT-SIP-IP)[[:space:]]' | sed 's/^/  /' || true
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
      printf '%s\n' "$SQL" | on "$PSQL" > /dev/null
      echo "written: the apps profile ($(grep -c "'as internal', now())" <<<"$SQL") settings as internal, the rest PhotonVox A1's) and" \
        "the event guard's allow for 127.0.0.1/32 (photonvox-local, applied by no profile)"
    fi
    if running apps; then
      echo "the apps profile is already running"
    else
      # What FreeSWITCH would load, checked again just before the start: a profile row that is off or names another host, or a missing
      # event-guard allow, would make a start (or a restart) fail or leave 127.0.0.1 open to the event guard.
      v=$(state | ap verify-db --target $TARGET) \
        || { grep '^FAIL' <<<"$v" >&2; echo "STOP: the apps rows fail the checks above: nothing started or restarted" >&2; exit 1; }
      on "rm -f $CACHE"
      on "fs_cli -x reloadxml" > /dev/null
      on "fs_cli -x 'sofia profile apps start'" | sed 's/^/fs_cli: /'
      if wait_for apps up; then
        echo "the apps profile started without a FreeSWITCH restart"
      elif [ $RESTART = 1 ]; then
        echo "the apps profile did not start; restarting FreeSWITCH (--restart): $(count calls) calls drop now, the production demo's included"
        on "rm -f $CACHE"
        on "systemctl restart freeswitch"
        WAIT=$((WAIT * 3))
        wait_for internal up && wait_for apps up || { echo "FAIL  FreeSWITCH came back without internal or apps running: look now" >&2; exit 1; }
        echo "FreeSWITCH restarted; internal and apps run"
      else
        echo "STOP: the apps profile did not start. The rows are written and the cache is clear; the fix is a FreeSWITCH restart in a" \
          "window Connor OKs (every call drops, the production demo's too): engine/staging/apps-profile.sh apply --restart." \
          "Never 'sofia profile … restart'. To take the rows back: engine/staging/apps-profile.sh undo" >&2
        exit 1
      fi
    fi
    bad=0
    verify || bad=1
    after=$(count registrations)
    if [ "${after:-0}" -ge "${regs:-0}" ]; then echo "ok    registrations not fewer than before ($regs -> $after)"
    else echo "FAIL  registrations fell ($regs -> $after): look at internal now"; bad=1; fi
    echo "      calls: $calls before, $(count calls) after (the demo's come and go by themselves)"
    exit $bad
    ;;
  verify) verify ;;
  undo)
    S=$(state)
    backup "$S"
    if running apps; then
      echo "stopping the apps profile: its registrations and calls end ($(on "fs_cli -x 'sofia status profile apps'" | grep -E '^REGISTRATIONS' | tr -s ' \t' ' ' || true))"
      on "fs_cli -x 'sofia profile apps stop'" | sed 's/^/fs_cli: /'
      # The event guard's allow stays while anything could still send it a wrong password.
      wait_for apps down || { echo "STOP: the apps profile is still running; its rows and the event guard's allow are kept" >&2; exit 1; }
    fi
    on "$PSQL" > /dev/null <<'SQL'
begin;
delete from v_sip_profile_settings where sip_profile_uuid in (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'apps');
delete from v_sip_profile_domains where sip_profile_uuid in (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'apps');
delete from v_sip_profiles where sip_profile_name = 'apps';
delete from v_access_control_nodes where access_control_uuid in (select access_control_uuid from v_access_controls where access_control_name = 'photonvox-local');
delete from v_access_controls where access_control_name = 'photonvox-local';
commit;
SQL
    on "rm -f $CACHE"
    S=$(state)
    echo "removed: apps profiles left $(printf '%s\n' "$S" | field apps_profiles), photonvox-local rows left $(printf '%s\n' "$S" | field guard)"
    ;;
esac
