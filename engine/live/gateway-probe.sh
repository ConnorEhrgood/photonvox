#!/usr/bin/env bash
# A probe beside a trunk that signs in by address (December audit, VOX-B-2; docs/911-SECOND-WAY-OUT.md). Tried on staging on 2026-12-23
# beside a stand-in trunk; on CT 600 only with Connor's go, for each command. Runs ON the engine, as root:
#   gateway-probe.sh check <gateway name>                       read only: the trunk, its probe, and whether the carrier answers the probe
#   gateway-probe.sh apply <gateway name> --target <hostname>   one row more in FusionPBX's gateways, and a rescan of that SIP profile
#   gateway-probe.sh undo  <gateway name> --target <hostname>   that row away again
# Why: FreeSWITCH asks a trunk that signs in by address nothing, so it calls the trunk UP whether the carrier is there or not. It can ask (the
# gateway's `ping`, a SIP OPTIONS every so often), but NOT ON THE TRUNK ITSELF: when the question goes unanswered FreeSWITCH marks the gateway
# DOWN and then refuses every call through it by itself, 911 included, even if the carrier would have taken the call (mod_sofia.c,
# "Gateway is down!"). So the question is asked by a second gateway to the same place, on the same SIP profile, from the same address and port,
# that no dial plan names. It can go DOWN without stopping a single call. vox-agent (0.7.0) reports its answer as the trunk's.
# The probe: `<name>-probe`, id uuid5(<the trunk's id>, "photonvox-probe"), a copy of the trunk's own row with ping on: every 30 seconds, DOWN when
# the first question goes unanswered, later after three in a row (about 3 minutes). Any answer counts but 408 and 503, a refusal too: somebody
# is there.
set -euo pipefail
export LC_ALL=C LANG=C
CMD=${1:-} NAME=${2:-}; TARGET='' CALLS_OK=0
[[ "$CMD" =~ ^(check|apply|undo)$ ]] && [[ "$NAME" =~ ^[A-Za-z0-9_.-]{1,60}$ ]] || { echo "usage: gateway-probe.sh check|apply|undo <gateway name> [--target <hostname>] [--calls-ok]" >&2; exit 2; }
shift 2
while [ $# -gt 0 ]; do case $1 in --target) TARGET=${2:-}; shift; shift || true ;; --calls-ok) CALLS_OK=1; shift ;; *) echo "unknown option $1" >&2; exit 2 ;; esac; done
WAIT=${PROBE_WAIT:-75}
MARK="PhotonVox probe: only asks whether the carrier answers; never route a call to it"
q() { ( cd / && sudo -u postgres psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 "$@" ); }
H=$(fs_cli -x hostname | tr -d '\r' | head -n 1)
[[ "$H" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*$ ]] || { echo "STOP: FreeSWITCH does not answer here" >&2; exit 1; }
if [ "$CMD" != check ]; then
  [ -n "$TARGET" ] || { echo "STOP: --target <hostname> is needed; this machine is $H" >&2; exit 2; }
  [ "$TARGET" = "$H" ] || { echo "STOP: this is $H, not $TARGET; nothing was done" >&2; exit 1; }
fi
ROW=$(q -F' ' -c "select gateway_uuid, profile, coalesce(register::text, 'false'), coalesce(nullif(ping::text, ''), '0') from v_gateways where gateway = '$NAME' and enabled is true")
[ "$(grep -c . <<<"$ROW" || true)" = 1 ] || { echo "STOP: $(grep -c . <<<"$ROW" || true) enabled gateways are named $NAME, wanted one" >&2; exit 1; }
read -r GID PROFILE REGISTERS PINGS <<<"$ROW"
[[ "$PROFILE" =~ ^[A-Za-z0-9_-]+$ ]] || { echo "STOP: the gateway's SIP profile has an odd name" >&2; exit 1; }
PID=$(python3 -c "import uuid, sys; print(uuid.uuid5(uuid.UUID(sys.argv[1]), 'photonvox-probe'))" "$GID")
CACHE=/var/cache/fusionpbx/$H.configuration.sofia.conf

facts() {   # facts <gateway id>: "<state> <status> <pingfreq> <ms of the last answer>" as FreeSWITCH has it, or "absent" (logins are never read)
  fs_cli -x 'sofia xmlstatus gateway' | python3 -c "
import sys, xml.etree.ElementTree as ET
try: root = ET.fromstring(sys.stdin.read().strip() or '<gateways/>')
except ET.ParseError: root = ET.Element('gateways')
f = [g for g in root.iter('gateway') if g.findtext('name') == sys.argv[1]]
print(*[(f[0].findtext(k) or '?').strip() for k in ('state', 'status', 'pingfreq', 'pingtime')]) if f else print('absent')" "$1"
}
show() {
  local t p; t=$(facts "$GID"); p=$(facts "$PID")
  echo "trunk $NAME on $PROFILE: $t$([ "$REGISTERS" = true ] && echo ' (it registers: FreeSWITCH knows by itself)' || true)"
  [ "$PINGS" = 0 ] || echo "FAIL  the trunk itself has a ping ($PINGS): a carrier that does not answer it stops every call through it, 911 included. Take it off"
  case $p in
    absent) echo "probe: none" ;;
    *" UP "*" 0.00") echo "probe: asked, no answer yet (look again in 5 minutes)" ;;
    *" UP "*) echo "probe: the carrier ANSWERS (${p##* } ms)" ;;
    *) echo "probe: the carrier does NOT answer the question ($p). When calls work all the same, it never answers it: undo, and ask the carrier" ;;
  esac
}
quiet() {   # a rescan leaves calls and the other gateways alone (docs/ENGINE-CHAT-OFF.md (d)); wait for a quiet moment all the same
  local c; c=$(fs_cli -x 'show channels count' | tr -dc '0-9')
  [ "${c:-0}" = 0 ] || [ $CALLS_OK = 1 ] || { echo "STOP: $c channel(s) up; wait, or --calls-ok. Nothing was done" >&2; exit 1; }
}

case "$CMD" in
  check) show; [ "$PINGS" = 0 ] || exit 1 ;;
  apply)
    [ "$REGISTERS" != true ] || { echo "STOP: $NAME registers with its carrier: its own state already says whether the carrier answers" >&2; exit 1; }
    [ "$PINGS" = 0 ] || { echo "STOP: $NAME itself has a ping ($PINGS). Take that off first: an unanswered one stops every call through it, 911 included" >&2; exit 1; }
    there=$(q -c "select count(*) from v_gateways where gateway_uuid = '$PID'")
    [ "$there" = 0 ] || [ "$(facts "$PID")" = absent ] || { echo "the probe is there already"; show; exit 0; }
    quiet; BEFORE=$(facts "$GID")
    # The trunk's own row, copied in the database (its login never leaves it), with another id and name, and the ping. A run that ended before
    # its rescan left the row and no probe: then only the rescan is missing.
    [ "$there" != 0 ] || q > /dev/null <<SQL
begin;
create temp table probe on commit drop as select * from v_gateways where gateway_uuid = '$GID';
update probe set gateway_uuid = '$PID', gateway = '$NAME-probe', register = false, ping = '30', ping_min = '1', ping_max = '3', description = '$MARK', insert_date = now();
insert into v_gateways select * from probe;
commit;
SQL
    rm -f "$CACHE"
    fs_cli -x "sofia profile $PROFILE rescan" | tr -d '\r' | grep . | head -n 2
    echo "asking for up to $WAIT seconds"
    for ((i = 0; i < WAIT; i += 5)); do sleep 5; case "$(facts "$PID")" in absent|*" 0.00") ;; *) break ;; esac; done
    show
    [ "$(facts "$PID")" != absent ] || { echo "FAIL  FreeSWITCH did not take the probe: undo" >&2; exit 1; }
    AFTER=$(facts "$GID"); [ "$BEFORE" = "$AFTER" ] && echo "ok    the trunk itself is as it was" || { echo "FAIL  the trunk changed: $BEFORE, now $AFTER: undo, and look" >&2; exit 1; } ;;
  undo)
    used=$(q -c "select (select count(*) from v_dialplans where dialplan_xml like '%$PID%') + (select count(*) from v_dialplan_details where dialplan_detail_data like '%$PID%')")
    [ "$used" = 0 ] || { echo "STOP: $used dial plan rows name the probe. No call may go through it: take those out first" >&2; exit 1; }
    n=$(q -c "with x as (delete from v_gateways where gateway_uuid = '$PID' and description = '$MARK' returning 1) select count(*) from x")
    rm -f "$CACHE"
    fs_cli -x "sofia profile $PROFILE killgw $PID" | tr -d '\r' | head -n 1 || true
    for i in 1 2 3 4 5 6 7 8 9 10; do [ "$(facts "$PID")" != absent ] || break; sleep 1; done      # it is only marked: until its next round the engine still answers for it
    echo "removed: $n row"; show ;;
esac
