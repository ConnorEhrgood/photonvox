#!/usr/bin/env bash
# FreeSWITCH's program files on an engine: keep them, put another build in their place, go back (docs/ENGINE-UPGRADE.md; run on staging only so
# far). Runs ON the engine, as root. The build is made on staging and packed there, so nothing is compiled beside customers' calls.
#   switch-files.sh pack <folder>                               this engine's program files into <folder>/switch-<version>.tar.gz (read only)
#   switch-files.sh check <files.tar.gz>                        read only: what is in it, what this engine would miss, calls up now
#   switch-files.sh install <files.tar.gz> --target <hostname>  check, then: the present files kept in /root/photon-changes/switch-<time>,
#                                                               FreeSWITCH stopped, the files put in place, FreeSWITCH started. When the SIP
#                                                               profiles that ran before do not all run again within 30 seconds, it puts the
#                                                               kept files back by itself and starts those
#   switch-files.sh back <kept folder> --target <hostname>      the same with the files a run of install kept
# While FreeSWITCH is down (3 to 5 seconds; about 40 when it goes back by itself) nobody can call, 911 included, and every call up ends: `install` and `back` refuse while a
# call is up (--calls-ok goes ahead) and want this machine's own name, so a command meant for staging never stops the live engine.
# A connection that is lost meanwhile stops nothing: the run ends as it would have, and its words are in the kept folder's `log`. The same command
# again, when its files are in place and FreeSWITCH runs, does nothing: no second outage, and no kept folder that holds the new files as "the old ones".
# What it moves: the binaries, the modules, libfreeswitch, libks2, and the sofia-sip and spandsp libraries. Never the configuration, the
# database, the sounds, voicemail or recordings: those are the same for both builds.
set -euo pipefail
R=${SWITCH_ROOT:-}                       # engine/tests only
WAIT=${SWITCH_WAIT:-30}                  # proven on staging: the profiles run 2 seconds after the start
KEEPS=$R/root/photon-changes
umask 022
usage() { sed -n '4,13p' "$0" | sed 's/^# \{0,3\}//' >&2; exit 2; }
files() { ( cd "${1:-$R/}" && ls -d usr/bin/{freeswitch,fs_cli,fs_encode,fs_ivrd,fs_tts,gentls_cert,tone2wav} usr/lib/libfreeswitch.so* usr/lib/libks2.so* \
              usr/lib/freeswitch usr/local/lib/libsofia-sip-ua.so* usr/local/lib/libspandsp.so* 2> /dev/null || true ); }
copy() { files "$1" | tar -C "$1" -cf - -T - | tar -C "$2" -xpf -; }     # copy <from> <to>: only those files; the folders above them keep their mode
version() { LD_LIBRARY_PATH="$1/usr/lib:$1/usr/local/lib" "$1/usr/bin/freeswitch" -version 2> /dev/null | sed -n 's/^FreeSWITCH version: //p' | head -n 1 || true; }
profiles() { fs_cli -x 'sofia status' 2> /dev/null | awk '$2 == "profile" && /RUNNING/ { print $1 }' | sort -u || true; }
gateways() { fs_cli -x 'sofia status gateway' 2> /dev/null | awk '$1 ~ /::/ && $1 != "Profile::Gateway-Name" { print $1 " " $3 }' | sort || true; }
count() { fs_cli -x "show $1 count" 2> /dev/null | tr -dc '0-9' || true; }
CMD=${1:-} ARG=${2:-}; [ $# -ge 2 ] || usage; shift 2
TARGET='' CALLS_OK=0
while [ $# -gt 0 ]; do case $1 in --target) TARGET=${2:-}; shift 2 || usage ;; --calls-ok) CALLS_OK=1; shift ;; *) usage ;; esac; done
DROP=$R/run/systemd/system/freeswitch.service.d
quick() {   # for this restart only, by a file in /run: 1 s to stop, not 45 (after days up FreeSWITCH does not end by itself and systemd kills it at the
            # limit anyway), and without the service's 10 s sleep before a start, which is meant for a boot (both measured on staging, 2026-12-22)
  mkdir -p "$DROP"
  { echo '[Service]'; echo 'TimeoutStopSec=1s'; echo 'ExecStartPre='; systemctl cat freeswitch 2> /dev/null | grep '^ExecStartPre=' | grep -v '^ExecStartPre=/bin/sleep ' || true; } > "$DROP/photon-switch.conf"
  systemctl daemon-reload || true
}
slow() { [ -e "$DROP/photon-switch.conf" ] || return 0; rm -f "$DROP/photon-switch.conf"; rmdir "$DROP" 2> /dev/null || true; systemctl daemon-reload || true; }
last() { ls -dt "$KEEPS"/switch-*/profiles 2> /dev/null | head -n 1 | sed 's#/profiles$##' || true; }      # the folder the newest run kept
W=''; trap 'slow; [ -z "$W" ] || rm -rf "$W"' EXIT

look() {   # look <folder holding usr/>: everything this engine needs is in it (or on this machine); prints what is wrong and returns 1
  local d=$1 bad=0 miss m
  [ -x "$d/usr/bin/freeswitch" ] && [ -f "$d/usr/lib/freeswitch/mod/mod_sofia.so" ] || { echo "STOP: no FreeSWITCH in $ARG" >&2; return 1; }
  echo "the new files: $(version "$d")"
  echo "here now:      $(version "$R")"
  miss=$(LD_LIBRARY_PATH="$d/usr/lib:$d/usr/local/lib" ldd "$d"/usr/bin/freeswitch "$d"/usr/lib/freeswitch/mod/*.so 2> /dev/null | awk '/not found/ { print $1 }' | sort -u | paste -sd' ' -)
  [ -z "$miss" ] || { echo "STOP: libraries this machine does not have: $miss (apt-get install --no-install-recommends, docs/ENGINE-UPGRADE.md)" >&2; bad=1; }
  miss=''
  for m in $(sed 's/<!--.*-->//' "$R/etc/freeswitch/autoload_configs/modules.conf.xml" | sed -n 's/.*<load module="\([a-z0-9_]*\)".*/\1/p' | sort -u); do
    [ -f "$d/usr/lib/freeswitch/mod/$m.so" ] || miss="$miss $m"
  done
  [ -z "$miss" ] || { echo "STOP: modules this engine loads and the new files do not have:$miss" >&2; bad=1; }
  return $bad
}
mine() {   # the guards of a command that stops FreeSWITCH
  local h; h=$(hostname)
  [ -n "$TARGET" ] || { echo "STOP: --target <hostname> is needed: this stops FreeSWITCH on the machine it runs on, and this one is $h" >&2; exit 2; }
  [ "$TARGET" = "$h" ] || { echo "STOP: this is $h, not $TARGET; nothing was done" >&2; exit 1; }
  quiet
}
quiet() {   # no call up, or --calls-ok
  local c; c=$(count channels)
  [ "${c:-0}" = 0 ] || [ $CALLS_OK = 1 ] || { echo "STOP: $c channel(s) up; wait, or --calls-ok ends them. Nothing was done" >&2; exit 1; }
}
same() {   # same <folder holding usr/>: its files, and no others, are in place here already
  local p; [ "$(files "$1")" = "$(files)" ] || return 1
  while read -r p; do diff -rq --no-dereference "$1/$p" "$R/$p" > /dev/null || return 1; done < <(files "$1")
}
put() {   # put <folder holding usr/>: FreeSWITCH stopped, its files replaced, started; 0 when every profile that ran before runs again
  local i now
  [ -e "$DROP/photon-switch.conf" ] || quick
  systemctl stop freeswitch || true
  files | ( cd "$R/" && xargs rm -rf )
  copy "$1" "$R/"
  ldconfig
  systemctl start freeswitch || true
  slow
  for ((i = 0; i <= WAIT; i++)); do
    now=$(profiles)
    [ -n "$now" ] && [ -z "$(comm -23 <(echo "$BEFORE") <(echo "$now"))" ] && return 0
    sleep 1
  done
  echo "FAIL  after $WAIT seconds these SIP profiles do not run: $(comm -23 <(echo "$BEFORE") <(profiles) | paste -sd' ' -)" >&2
  return 1
}
report() {
  echo "FreeSWITCH: $(fs_cli -x version | head -n 1)"
  echo "ok    SIP profiles running: $(profiles | paste -sd' ' -)"
  if [ "$GW" = "$(gateways)" ]; then echo "ok    gateways as before"; else echo "LOOK  gateways changed (a registering one needs a moment):"; diff <(echo "$GW") <(gateways) || true; fi
  [ "$(fs_cli -x 'global_getvar xml_disable_dtd' | tr -d '[:space:]')" = true ] && echo "ok    XML DTDs are off" || echo "LOOK  XML DTDs are ON (docs/ENGINE-CHAT-OFF.md)"
  echo "registrations: $REGS before, $(count registrations) now (phones come back within their registration time)"
}
swap() {   # swap <folder holding usr/>: keep, put, and go back when it does not come up
  BEFORE=$(profiles); GW=$(gateways); REGS=$(count registrations)
  # `back` is for the day the new build does not run: then the profiles to wait for are the ones that ran when its files were kept.
  if [ -n "$BEFORE" ] && same "$1"; then
    echo "ok    these files are in place here and FreeSWITCH runs: nothing was done. The files kept last: $(last)"; return 0
  fi
  [ -n "$BEFORE" ] || [ "$CMD" != back ] || { BEFORE=$(cat "$ARG/profiles" 2> /dev/null || true); [ -z "$BEFORE" ] || echo "FreeSWITCH does not run here now: going back all the same"; }
  [ -n "$BEFORE" ] || { echo "STOP: FreeSWITCH does not run here now, so there is nothing to compare with; look at that first. When a swap broke off here, the way back is: $0 back $(last) --target $TARGET" >&2; exit 1; }
  ( umask 077; mkdir -p "$KEEPS" ); KEEP=$(mktemp -d "$KEEPS/switch-$(date -u +%Y%m%dT%H%M%SZ)-XXX")      # mode 700
  copy "$R/" "$KEEP"; echo "$BEFORE" > "$KEEP/profiles"
  quick                                          # before the last look for calls: systemd's reload takes a third of a second, long enough for a call to begin
  ( quiet ) || { rm -rf "$KEEP"; exit 1; }       # again: unpacking and keeping took a while, and a call (a 911 call) may have begun
  # From here on nothing stops it half way: with the files gone and FreeSWITCH down, a script that ends with its connection would leave the
  # engine without phones. It goes on, goes back by itself when it must, and what it says is in $KEEP/log too.
  trap '' HUP INT TERM PIPE
  exec > >(tee -a "$KEEP/log") 2> >(tee -a "$KEEP/log" >&2)
  echo "kept: the present files in $KEEP. Way back: $0 back $KEEP --target $TARGET"
  if put "$1"; then report; return 0; fi
  echo "putting the kept files back" >&2
  if put "$KEEP"; then report >&2; echo "FAILED: the old FreeSWITCH runs again; nothing else changed. Its log: /var/log/freeswitch/freeswitch.log" >&2
  else echo "FAILED, and the old files do not come up either: LOOK NOW (journalctl -u freeswitch). Phones have no service, 911 included" >&2; fi
  exit 1
}

case "$CMD" in
  pack)
    v=$(version "$R"); [ -n "$v" ] || { echo "STOP: no FreeSWITCH here" >&2; exit 1; }
    mkdir -p "$ARG"; f=$ARG/switch-$(sed 's/[^0-9.].*//' <<<"$v").tar.gz
    files | tar -C "$R/" --owner=0 --group=0 -czf "$f" -T -
    echo "packed: $v"; ( cd "$ARG" && sha256sum "$(basename "$f")" ) ;;
  check|install)
    [ -s "$ARG" ] || { echo "STOP: no file $ARG" >&2; exit 1; }
    [ "$CMD" = check ] || mine
    mkdir -p "$R/var/tmp"; W=$(mktemp -d "$R/var/tmp/switch-files.XXXXXX"); chmod 755 "$W"
    tar -C "$W" --no-same-owner -xzf "$ARG"
    look "$W" || exit 1
    if [ "$CMD" = check ]; then echo "ok    nothing is missing here; channels up now: $(count channels), registrations: $(count registrations)"; else swap "$W"; fi ;;
  back)
    [ -d "$ARG/usr" ] || { echo "STOP: $ARG is not a folder install kept" >&2; exit 1; }
    mine; look "$ARG" || exit 1; swap "$ARG" ;;
  *) usage ;;
esac
