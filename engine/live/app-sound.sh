#!/usr/bin/env bash
# The two settings that FreeSWITCH 1.11.5 needs for app calls and does not switch on (docs/ENGINE-UPGRADE.md, 1c; December audit, VOX-B-1). Runs ON
# the engine, as root; on CT 600 only with Connor's go, on an evening of its own. BEFORE `apply` on an engine that carries customers' apps: one
# call each from real Safari and the Android app on an engine that has both on. Chromium, Firefox and WebKit were tried (staging, 2026-12-23).
#   app-sound.sh check                          read only: each setting in FusionPBX's rows, in vars.xml and in the running engine
#   app-sound.sh apply --target <hostname>      both on, now and after a restart; no restart, calls that are up go on
#   app-sound.sh undo  --target <hostname>      both off again
#   ice_verify_message_integrity=true               only who knows the call's own password may move its sound (GHSA-rc25-33hp-6mv2)
#   rtp_dtls_client_cert_verify_mode=fingerprint    only the app whose fingerprint is in the call may encrypt it (GHSA-8ghv-ccjr-4cx9). Never `full`:
#                                                   that asks for certificates of a known authority, which no browser has
# FreeSWITCH reads them when a call starts (switch_rtp.c), so new calls have them at once. Desk phones without WebRTC are not touched. FreeSWITCH
# 1.11.1 does not know the names and would say nothing, so `apply` refuses there.
set -euo pipefail
export LC_ALL=C
SETTINGS=(ice_verify_message_integrity=true rtp_dtls_client_cert_verify_mode=fingerprint)
VARS=${VARS_XML:-/etc/freeswitch/vars.xml} LIB=${SWITCH_LIB:-/usr/lib/libfreeswitch.so.1} KEEPS=${PHOTON_CHANGES:-/root/photon-changes}
MARK='Photon: app sound (docs/ENGINE-UPGRADE.md 1c)'
CMD=${1:-}
[[ "$CMD" =~ ^(check|apply|undo)$ ]] && { [ "$CMD" = check ] || { [ $# = 3 ] && [ "$2" = --target ]; }; } \
  || { echo "usage: app-sound.sh check | apply --target <hostname> | undo --target <hostname>" >&2; exit 2; }
[ "$CMD" = check ] || [ "$3" = "$(hostname)" ] || { echo "STOP: this is $(hostname), not $3; nothing was done" >&2; exit 1; }
pg() { ( cd / && runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 "$@" ); }
now() { local v; v=$(fs_cli -x "global_getvar $1" | tr -d '[:space:]') || return 1; [[ "$v" == -ERR* ]] && v=''; echo "$v"; }
row() { pg -c "select coalesce(string_agg(coalesce(var_value, ''), ','), '') from v_vars where var_name = '$1' and var_enabled is true"; }
file() { sed -n "s/.*cmd=\"set\" data=\"$1=\([^\"]*\)\".*/\1/p" "$VARS" | paste -sd, -; }
show() {   # 0 when every setting reads the same in all three places
  local bad=0 on=0 s n v a b c
  for s in "${SETTINGS[@]}"; do
    n=${s%%=*} v=${s#*=}; a=$(row "$n") b=$(file "$n") c=$(now "$n")
    if [ "$a:$b:$c" = "$v:$v:$v" ]; then on=$((on + 1)); echo "ok    $n is $v, now and after a restart"
    elif [ "$a:$b:$c" = "::" ]; then echo "off   $n"
    else echo "FAIL  $n: '$a' in FusionPBX's rows, '$b' in vars.xml, '$c' in the running engine; $v everywhere, or nowhere"; bad=1; fi
  done
  [ $on = 0 ] || [ $on = ${#SETTINGS[@]} ] || { echo "FAIL  only one of the two is on"; bad=1; }
  return $bad
}
case "$CMD" in
  check) show ;;
  apply)
    for s in "${SETTINGS[@]}"; do
      n=${s%%=*} v=${s#*=}
      grep -qa "$n" "$LIB" || { echo "STOP: the FreeSWITCH here does not know $n (it is older than 1.11.2) and would ignore it; nothing was done" >&2; exit 1; }
      a=$(row "$n"); [ -z "$a" ] || [ "$a" = "$v" ] || { echo "STOP: somebody has set $n to '$a' in FusionPBX; look at that first. Nothing was done" >&2; exit 1; }
    done
    ( umask 077; mkdir -p "$KEEPS" ); D=$(mktemp -d "$KEEPS/app-sound-$(date -u +%Y%m%dT%H%M%SZ)-XXX"); cp -p "$VARS" "$D/vars.xml"; echo "kept: $D/vars.xml"
    for s in "${SETTINGS[@]}"; do
      n=${s%%=*} v=${s#*=} line="<X-PRE-PROCESS cmd=\"set\" data=\"$s\" />"
      pg -c "insert into v_vars (var_uuid, var_category, var_name, var_value, var_command, var_hostname, var_enabled, var_description, insert_date)
             select gen_random_uuid(), 'Security', '$n', '$v', 'set', null, true, '$MARK', now() where not exists (select 1 from v_vars where var_name = '$n')"
      if [ -z "$(file "$n")" ]; then
        if grep -q '^[[:space:]]*</include>' "$VARS"; then sed -i "s|^[[:space:]]*</include>|$line\n&|" "$VARS"; else echo "$line" >> "$VARS"; fi
      fi
      fs_cli -x "global_setvar $s" > /dev/null
    done
    show && echo "New app calls use them. Now one app call each way with sound, from every kind of app a customer here has; no sound: undo" ;;
  undo)
    for s in "${SETTINGS[@]}"; do
      n=${s%%=*}
      pg -c "delete from v_vars where var_name = '$n'"
      sed -i "/cmd=\"set\" data=\"$n=/d" "$VARS"
      fs_cli -x "global_setvar $n=" > /dev/null
    done
    show ;;
esac
