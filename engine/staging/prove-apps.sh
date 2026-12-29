#!/usr/bin/env bash
# A1's staging proofs (docs/A1-PLAN.md §14): L1's M1, the first call, and L2's GATE A1 and operational proofs, with the headless devices of
# engine/staging/a1/device.mjs, SIPp desk phones and the SIPp upstream on LXC 800 (scripts/sipp.sh), against the real vox-gateway, the
# `apps` profile and coturn on CT 610 and the dev stack's vox-api, seeded by scripts/dev-stack.sh seed-a1. Run by the lead from the runner:
#   engine/staging/prove-apps.sh m1                  L1 steps 8-10: pair, connect, the echo, a desk phone both ways (with the numbers to record)
#   engine/staging/prove-apps.sh m2 [proof ...]      L2's table, every proof or those named (1-16): engine/staging/prove-apps.sh m2 4 6 12
#   engine/staging/prove-apps.sh --list              what each proof does; touches no host
#   engine/staging/prove-apps.sh --check-number <n>  0 if a proof may dial <n>, 2 if it never may (the guard below)
# Needs, as L1 leaves them: a1-firewall.sh, webrtc.sh, apps-profile.sh, coturn and gateway/install.sh applied on CT 610; agent/install.sh
# --gateway; the dev stack up with seed-a1 done (its ~/.config/photonvox/a1-phones.json holds the desk phones' SIP passwords, read as
# lib.sh's pw reads, never printed); web/'s node_modules (npm ci); LXC 800's SIPp image REBUILT from this branch's sipp/ (scripts/sipp.sh
# build): the desk phones here give phone-answer.xml's answer_delay, which an older image's scenario lacks, and SIPp then exits at once (a
# FAIL line says so). The devices' profiles are ~/.config/photonvox/a1-devices/<name>, paired here once (a code piped from `manage
# pairing-code`, never shown).
# Never dials 911, 933, 988, 112 or an N11 (docs/DEV.md, "Security must-haves"): every number a proof dials passes `safe` first, and device.mjs refuses them on
# its own. The emergency rules are proven against the gateway's in-process fakes only. scripts/staging-check.sh runs at the start (a
# failure stops everything before a call) and again at the end, whatever happened: a failure then is a failed run (exit 1). The SIPp
# containers are removed at the end; the devices' profiles stay (`device.mjs <name> forget` removes one).
# Sign-out (#7) goes through the self route with $A1_SELF_TOKEN (a dev Zitadel token for Cy's person: a1-subjects.json's u-cy; those tries'
# devices are enrolled with it, PhotonID's way in, since a device paired by code belongs to no person; vox-api takes 20 enrollments an hour
# a person) and the admin route with $A1_ADMIN_TOKEN (the A1 admin's), in turn; with neither, through the system's own path (sync.revoke,
# bump, push). A token goes to device.mjs on standard input and to curl in a 0600 file, never on a command line.
# Not automated (each named where it falls; the lead does them by hand): L2 #7's self or admin route when its token is not given; L2 #11's
# allocation toward 10.10.0.80 (turnutils_uclient); #14 (limit_max, an ICE restart after a network drop); #15 (the web softphone, P10);
# and in #16 the SIGTERM drain, --rollback (it proves something only while vox-gateway.prev is another build; #16 prints what it is),
# set-gateway off and the swarm (seed-domain left vox-agent in 0.4.0; FusionPBX's upgrade.php --defaults is a by-hand check, A1-PLAN §12.8 #8).
# L2 #6's "slot reported" is the gateway's slot reaching the device (docs/A1-PLAN.md §12.7 as built); were it missing, the pickup would
# still run from valet_info's slot.
set -uo pipefail
cd "$(dirname "$0")/../.."

# ---- the guard: what a proof never dials (device.mjs `forbidden` is the same rule; engine/tests/test_a1_harness.py holds them equal) ----
# Anything but ASCII digits and * # + - ( ) . and space is never dialed (full-width or other scripts' digits, invisible characters,
# letters); then 8 digits or fewer that end in an N11, 933, 988 or 112 are not either (9911, 1911, *67411: FusionPBX's call privacy code
# transfers to what follows). The character lists are spelled out: a range would follow the locale.
safe() {
  local d
  [[ $1 == *[!0123456789*#+\(\).\ -]* ]] && return 1
  d=${1//[!0123456789]/}
  [ ${#d} -le 8 ] && [[ $d =~ ([23456789]11|933|988|112)$ ]] && return 1
  return 0
}
if [ "${1:-}" = --check-number ]; then
  [ $# = 2 ] || { echo "usage: prove-apps.sh --check-number <number>" >&2; exit 2; }
  safe "$2" && exit 0
  echo "never dialed: $2" >&2; exit 2
fi

PROOFS_M2=(
  "1  browser and desk phone, both ways: Opus on the app leg, audio from the desk phone (SIPp's tone)"
  "2  browser to the SIPp upstream (the site's caller ID shown); the DID to 201 rings the desk phone and the browser"
  "3  browser to browser (202 rings the app only): audio both ways"
  "4  ring together: the desk phone answers first, then the browser first; the other stops (answered_elsewhere, CANCEL cause=200)"
  "5  blind and attended transfer from the browser; nothing left in show channels"
  "6  park from one browser, pickup from another: the slot reported by the gateway, audio after"
  "   pickup (from valet_info's slot when the gateway gave none)"
  "7  sign-out (self with \$A1_SELF_TOKEN, admin with \$A1_ADMIN_TOKEN, in turn; else the system's path), a device on a call to 201:"
  "   from the API call to signed_out/4410, to its registration gone from apps, to 201's BYE; \$A1_SIGNOUT_TRIES tries (20), each p95"
  "   under 5 s; the reconnect refused (4410); [by hand] a route whose token is not given"
  "8  the dev API stopped: calls in and out; the gateway restarted while it is down serves from disk"
  "9  ring=app (202): its desk phone silent for a direct call (and recorded for its ring group and a page); its tab closed: voicemail;"
  "   Eve (205, the annex hangs up unreachable calls): not answered; ring=desk (204): the browser not rung (and ready throughout)"
  "10 a page (250) to a group with 201: the browser is not rung (and ready throughout), the gateway's 480 to it in its log"
  "11 relay only through coturn over UDP, TCP and TLS (the echo); [by hand] an allocation toward 10.10.0.80 refused"
  "12 a replayed connect, another key's signature, a wrong host: 4401 each; a good one is ready"
  "13 from the browser: a premium and an international number refused by the engine, nothing at the upstream; a transfer to one too"
  "14 [by hand] limit_max with a desk phone and three browsers; an ICE restart after a forced network drop"
  "15 [by hand, P10] the web softphone against the real gateway, screenshots"
  "16 install.sh --when-idle during a call waits, then restarts after it; what vox-gateway.prev now is; [by hand] SIGTERM drain, --rollback"
  "   (needs another build in .prev), set-gateway off, the swarm"
)
if [ "${1:-}" = --list ]; then
  echo "m1: pair the devices; cy (203) connects (ms to ready); the echo *9196: Opus, DTLS-SRTP, the tone back, nothing lost; 203 calls the"
  echo "    desk phone 201, and 201 calls 203 (audio from its tone); records ms to ready, to ring, ring to answer, to answer, gateway memory"
  echo "m2:"; printf '  %s\n' "${PROOFS_M2[@]}"
  exit 0
fi
MODE=${1:-}; shift || true
[[ "$MODE" = m1 || "$MODE" = m2 ]] || { echo "usage: engine/staging/prove-apps.sh m1 | m2 [proof ...] | --list | --check-number <n>" >&2; exit 2; }
for n in "$@"; do [[ $n =~ ^([1-9]|1[0-6])$ ]] || { echo "a proof is 1 to 16" >&2; exit 2; }; done
WANT=" ${*:-1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16} "

DOMAIN=a1.vox.test
STAGING=root@10.10.0.60 STAGING_KEY=~/.ssh/vox_staging
PHONES="201:5121 202:5122 204:5124"            # SIPp desk phones on LXC 800 (prove-publish.sh uses 5092-5096, the demo 5200)
ORG=$(sed -n 's/^ORG = uuid.UUID("\(.*\)")$/\1/p' api/scripts/dev_a1_seed.py)
DID=$(sed -n 's/^ADA_NUMBER, GROUP_NUMBER, ANNEX_NUMBER = "\(+[0-9]*\)", "\(+[0-9]*\)", "\(+[0-9]*\)"$/\1 \2 \3/p' api/scripts/dev_a1_seed.py)
read -r ADA_NUMBER GROUP_NUMBER _ <<<"$DID"
PHONES_FILE=~/.config/photonvox/a1-phones.json
pw() { python3 -c "import json,pathlib,sys; print(json.loads(pathlib.Path(sys.argv[1]).expanduser().read_text())[sys.argv[2]])" "$PHONES_FILE" "$1"; }
. engine/staging/lib.sh
DEVSTACK="cd /root/vox-dev && docker compose -f docker-compose.yml -f docker-compose.dev-lxc.yml"
manage() { ssh lxc800 "$DEVSTACK exec -T api python -m app.manage $(printf '%q ' "$@")"; }
D() { node engine/staging/a1/device.mjs "$@"; }
T=$(mktemp -d)
field() { python3 -c "import json,sys; d=json.loads(sys.argv[1] or '{}')
for k in sys.argv[2].split('.'):
    d = d.get(k) if isinstance(d, dict) else (d[int(k)] if isinstance(d, list) and k.isdigit() and int(k) < len(d) else None)
print('' if d is None else (json.dumps(d) if isinstance(d, (dict, list)) else d))" "$1" "$2"; }
note() { echo "      $*"; }
want() { [[ "$WANT" == *" $1 "* ]]; }
header() { echo; echo "== $*"; }

[ -n "$ORG" ] && [ -n "$ADA_NUMBER" ] || { echo "cannot read the A1 test's organization and numbers from api/scripts/dev_a1_seed.py" >&2; exit 2; }
[ -f "$PHONES_FILE" ] || { echo "no $PHONES_FILE: run scripts/dev-stack.sh seed-a1 first" >&2; exit 2; }

# ---- devices: each a long-lived headless Chromium in serve mode; `tell` sends a command, `hear` reads its JSON line, `ask` does both ----
declare -A IN OUT
serve() {     # serve <name> [device options]: start it (its session opens on the first command that needs one)
  local n=$1; shift
  mkfifo "$T/$n.in" "$T/$n.out"
  D "$n" "$@" serve < "$T/$n.in" > "$T/$n.out" 2>> "$T/$n.err" &
  local fi fo
  exec {fi}>"$T/$n.in"; exec {fo}<"$T/$n.out"
  IN[$n]=$fi OUT[$n]=$fo
}
tell() { local n=$1; shift; printf '%s\n' "$*" >&"${IN[$n]}"; }
hear() { local line; IFS= read -r -t "${2:-150}" line <&"${OUT[$1]}" || line='{"ok": false, "error": "no answer from the device"}'; echo "$line"; }
ask() { local n=$1; shift; tell "$n" "$@"; hear "$n"; }
unserve() {   # unserve <name>: quit it (its tab closes)
  local n=$1
  [ -n "${IN[$n]:-}" ] || return 0
  tell "$n" quit; exec {IN[$n]}>&-; cat <&"${OUT[$n]}" > /dev/null; exec {OUT[$n]}<&-
  unset "IN[$n]" "OUT[$n]"; rm -f "$T/$n.in" "$T/$n.out"
}
ok() { [ "$(field "$1" ok)" = True ]; }

# A desk phone's OUTGOING calls come from the demo's routed network (docs/DEMO.md §2: 172.31.61.0/29 on LXC 800, routed back by CT 610's
# vox-demo-sim-route), not from LXC 800's 10.10.0.80: that address is in staging's providers list, which the internal profile applies to
# every request, so a call from it skipped digest and landed in the public context (UNALLOCATED_NUMBER for 203; L1, 2026-12-12; SPIKES
# §1c). The answering phones stay on 10.10.0.80, as the demo's do: a routed Docker network lets a container's own calls out but not an
# INVITE in (FreeSWITCH's INVITE to a phone registered from 172.31.61.3 went unanswered), and calls TO a phone do not meet the list.
DESK_NET=vox-demo-sim-phones
DESK_CALL_IP=172.31.61.6       # one SIPp at a time places desk calls; the demo's phones use .2

# A SIPp desk phone, answering after <delay ms> (phone-answer.xml's answer_delay), registered first.
phone() {   # phone <extension> [delay ms]
  local ext=$1 port; port=$(tr ' ' '\n' <<<"$PHONES" | sed -n "s/^$ext://p")
  $SIPP stop ph$ext
  [ "$(register $ext $port)" = 0 ] || { echo "FAIL  desk phone $ext did not register" >&2; return 1; }
  $SIPP start ph$ext -sf /scenarios/phone-answer.xml -set answer_delay "${2:-0}" -i 10.10.0.80 -p $port -mi 10.10.0.80
  sleep 1
  alive ph$ext        # an image older than sipp/scenarios/ has no answer_delay: SIPp exits at once (scripts/sipp.sh build)
}
# A call from a SIPp desk phone; `speak` plays SIPp's tone once answered (call-speak.xml). Every number passes `safe` first.
desk_call() {   # desk_call <name> <from ext> <to> <hold ms> [speak]
  safe "$3" || { echo "FAIL  refused to dial $3" >&2; echo 99; return; }
  local sf=call.xml; [ "${5:-}" = speak ] && sf=call-speak.xml
  SIPP_IP=$DESK_CALL_IP SIPP_NET=$DESK_NET $SIPP run "$1" -sf /scenarios/$sf -s "$3" -set from "$2" -set domain $DOMAIN -au "$2" -ap "$(pw "$2")" \
    -i $DESK_CALL_IP -p 5129 -mi $DESK_CALL_IP \
    -m 1 -d "$4" -timeout 40s 10.10.0.60:5060 > /dev/null 2>&1; local rc=$?; sleep 1; echo $rc
}
# A call from the SIPp upstream to one of the A1 test's numbers (in through the external profile, as a carrier's).
did_call() {    # did_call <name> <number> <hold ms> [speak]
  local sf=call.xml; [ "${4:-}" = speak ] && sf=call-speak.xml
  $SIPP run "$1" -sf /scenarios/$sf -s "$2" -set from 3105550199 -set domain 10.10.0.60 -i 10.10.0.80 -p 5128 -mi 10.10.0.80 -m 1 -d "$3" \
    -timeout 40s 10.10.0.60:5080 > /dev/null 2>&1; local rc=$?; sleep 1; echo $rc
}
cancels() { $SIPP log "$1" | grep -c '^CANCEL '; }
byes() { $SIPP log "$1" | grep -c '^BYE '; }
# Whether a device's contact (pv-<its id's 32 hex>, P6's sipua) is registered at FreeSWITCH's apps profile: 1, 0, or ? when unread.
registered() { local out; out=$(S "fs_cli -x 'sofia status profile apps reg'") || { echo '?'; return; }; grep -c "pv-$1@" <<<"$out"; }
# The gateway's 480s to auto-answer INVITEs (pages, intercom: D16) for one device since <epoch> (the engine's clock), from its log.
refused480() { S "journalctl -u vox-gateway -o cat --since @$2" | grep '"event":"auto_answer_refused"' | grep -c "\"device\":\"${1:0:8}\""; }
p95() { python3 -c 'import sys; v=sorted(int(x.split()[0]) for x in open(sys.argv[1]) if x.strip()); print(len(v), v[max(0, -(-95*len(v)//100)-1)] if v else -1, v[-1] if v else -1)' "$1"; }
channels() { S "fs_cli -x 'show channels count'" | grep -o '^[0-9]*' | head -n 1; }
audible() { python3 -c "import json,sys; d=json.loads(sys.argv[1]); a=d.get('audio') or {}; print('yes' if a.get('share_audible', 0) >= 0.6 else 'no')" "$1"; }

# Pair a device to a user once (a code from `manage pairing-code`, piped straight in; never shown).
pair() {   # pair <name> <user key>
  local info; info=$(D "$1" info 2>/dev/null | tail -n 1)
  if [ "$(field "$info" held)" = True ] && [ "$(field "$info" line.user)" = "$2" ]; then note "$1 is paired already (device $(field "$info" device_id | cut -c1-8))" >&2; return 0; fi
  manage pairing-code "$ORG" "$2" | D "$1" --again pair | tail -n 1
}

# The exit trap: devices and SIPp gone, the dev API up, staging-check.sh again. A run that left staging out of policy is a failed run,
# whatever the proofs said: every FAIL line shown, and exit 1.
cleanup() {
  local after=0
  for n in "${!IN[@]}"; do unserve "$n"; done
  for p in $PHONES; do $SIPP stop ph${p%:*}; done
  $SIPP stop up
  ssh lxc800 "$DEVSTACK start api" > /dev/null 2>&1 || true            # proof 8 stops it; never left stopped
  header "staging-check.sh (after)"
  bash scripts/staging-check.sh > "$T/after.txt" 2>&1 || after=$?
  if [ "$after" = 0 ]; then
    tail -n 2 "$T/after.txt"
  else
    grep '^FAIL' "$T/after.txt" || tail -n 5 "$T/after.txt"
    echo "FAIL  staging-check.sh failed after the run (exit $after): staging is out of policy"; fail=$((fail + 1))
  fi
  rm -rf "$T"
  echo; echo "$pass passed, $fail failed"
  [ "$after" = 0 ] || exit 1
}
trap cleanup EXIT

header "staging-check.sh (before): nothing runs unless it passes"
# The desk phones' network and CT 610's route back to it (scripts/demo-sim.sh up made both; the demo's own phones may be stopped).
ssh lxc800 "docker network inspect $DESK_NET > /dev/null 2>&1" || { echo "STOP: no Docker network $DESK_NET on LXC 800 (scripts/demo-sim.sh up makes it); no call was made"; trap - EXIT; rm -rf "$T"; exit 1; }
[ -n "$(S "ip route show 172.31.61.0/29")" ] || { echo "STOP: CT 610 has no route to 172.31.61.0/29 (vox-demo-sim-route.service); no call was made"; trap - EXIT; rm -rf "$T"; exit 1; }
if ! bash scripts/staging-check.sh > "$T/check.txt"; then cat "$T/check.txt"; echo "STOP: staging-check.sh failed; no call was made"; trap - EXIT; rm -rf "$T"; exit 1; fi
tail -n 2 "$T/check.txt"
check "the gateway serves the A1 test (gateway-status: this instance, the domain held, FreeSWITCH connected)" \
  "$(manage gateway-status staging | python3 -c 'import json,sys; d=json.load(sys.stdin); s=d.get("status") or {}; print(d.get("instance_matches"), (s.get("registry") or {}).get("domains", 0) >= 1, (s.get("fs") or {}).get("connected"))')" \
  "True True True"
for nu in ada:u-ada bob:u-bob cy:u-cy dee:u-dee eve:u-eve; do
  r=$(pair "${nu%:*}" "${nu#*:}")
  [ -z "$r" ] || check "${nu%:*} pairs with ${nu#*:}'s code" "$(field "$r" ok)" True
done
fresh_phones() { for p in $PHONES; do phone ${p%:*} "${1:-0}" || true; done; $SIPP stop up; $SIPP start up -sf /scenarios/upstream-uas.xml -i 10.10.0.80 -p 5071 -mi 10.10.0.80; sleep 1; alive up || true; }

# ================================================================================================================== M1 (L1 steps 8-10)
if [ "$MODE" = m1 ]; then
  header "M1: the first call"
  serve cy
  r=$(ask cy start)
  check "cy (203) connects to the gateway with its key, its line ready" "$(field "$r" state)/$(field "$r" line.state)" ready/ready
  note "connect to ready: $(field "$r" ms_to_ready) ms; features: $(field "$r" features)"
  r=$(ask cy call '*9196')
  check "cy calls the echo (*9196)" "$(field "$r" state)" active
  note "outgoing time to answer: $(field "$r" ms_to_answer) ms"
  m=$(ask cy measure 8); ask cy hangup > /dev/null
  check "  Opus on the app leg, DTLS-SRTP up" "$(field "$m" inbound.codec)/$(field "$m" dtls)" audio/opus/connected
  check "  the tone comes back, nothing lost" "$(audible "$m")/$(field "$m" inbound.packets_lost)" yes/0
  note "audio: $(field "$m" audio); path: $(field "$m" path)"
  fresh_phones
  r=$(ask cy call 201)
  check "cy (203) calls the desk phone 201: answered" "$(field "$r" state)" active
  m=$(ask cy measure 3); ask cy hangup > /dev/null
  # The app leg's codec from what the browser sends: phone-answer.xml answers without media, so there is no inbound RTP to name one.
  check "  the desk phone got one INVITE; the app leg is Opus over DTLS" "$(invites ph201)/$(field "$m" outbound.codec)/$(field "$m" dtls)" 1/audio/opus/connected
  tell cy answer-next 0
  desk_call o-201-203 201 203 8000 speak > "$T/m1" &
  r=$(hear cy); m=$(ask cy measure 4); wait $!; rc=$(cat "$T/m1")
  check "the desk phone 201 calls cy (203): the browser rings and answers" "$(field "$r" state)/$rc" active/0
  check "  the desk phone's tone is heard in the browser" "$(audible "$m")" yes
  note "INVITE to ring: about $(field "$r" ms_to_ring) ms after the device listened; answer to 200: $(field "$r" ms_ring_to_active) ms"
  note "gateway memory: $(S "systemctl show -p MemoryCurrent --value vox-gateway") bytes"
  exit $((fail > 0))
fi

# ================================================================================================================== M2 (L2's table)
header "M2: GATE A1's proofs"
for n in ada bob cy dee; do serve $n; r=$(ask $n start); check "$n connects" "$(field "$r" state)" ready; done
fresh_phones

if want 1; then
  header "1  browser and desk phone, both ways"
  r=$(ask cy call 201); m=$(ask cy measure 3); ask cy hangup > /dev/null
  check "cy calls the desk phone 201: answered, Opus over DTLS on the app leg" "$(field "$r" state)/$(field "$m" outbound.codec)/$(field "$m" dtls)" active/audio/opus/connected
  tell cy answer-next 0
  desk_call b1 201 203 8000 speak > "$T/b1" &
  r=$(hear cy); m=$(ask cy measure 4); wait $!; rc=$(cat "$T/b1")
  check "the desk phone calls cy: answered, the desk phone's tone heard in the browser" "$(field "$r" state)/$(audible "$m")/$rc" active/yes/0
  ask cy hangup > /dev/null
fi

if want 2; then
  header "2  outside calls"
  fresh_phones
  r=$(ask cy call 2125550123); ask cy hangup > /dev/null
  check "cy calls an outside number: the upstream answers" "$(field "$r" state)/$(invites up)" active/1
  # The number as the engine sends it upstream: ten digits on staging's route (as for HTC), so the last ten are what must show.
  # FusionPBX's gateway sends its own username in From (caller-id-in-from false), the caller ID in P-Asserted-Identity or Remote-Party-ID.
  from=$($SIPP log up | grep -i -m 3 -E '^(From|P-Asserted-Identity|Remote-Party-ID):' || true)
  check "  showing the site's caller ID ($ADA_NUMBER)" "$(grep -q "${ADA_NUMBER: -10}" <<<"$from" && echo yes)" yes
  [ -n "$from" ] && note "the upstream saw: $(tr '\n' ' ' <<<"$from" | cut -c1-240)"
  fresh_phones
  # 201's SIPp desk phone answers at once by default and would win the race (LOSE_RACE on the app leg): give it 9 s here.
  phone 201 9000; tell ada answer-next 0
  rc=$(did_call i-did "$ADA_NUMBER" 3000)
  r=$(hear ada)
  check "the DID $ADA_NUMBER rings the desk phone 201 and Ada's browser; the browser answers" "$(field "$r" state)/$rc/$(invites ph201)" active/0/1
  ask ada hangup > /dev/null; phone 201 0
fi

if want 3; then
  header "3  browser to browser"
  tell bob answer-next 0
  r=$(ask cy call 202); rb=$(hear bob)
  mc=$(ask cy measure 4); mb=$(ask bob measure 4); ask cy hangup > /dev/null
  check "cy calls Bob (202, the app only): both browsers active" "$(field "$r" state)/$(field "$rb" state)" active/active
  check "  each hears the other's tone" "$(audible "$mc")/$(audible "$mb")" yes/yes
fi

if want 4; then
  header "4  ring together"
  phone 201 1000; tell ada answer-next 6000
  rc=$(did_call i-desk-first "$ADA_NUMBER" 3000); r=$(hear ada)
  check "the desk phone answers first: the browser stops ringing (answered_elsewhere)" "$rc/$(field "$r" reason)" 0/answered_elsewhere
  phone 201 9000; tell ada answer-next 1000
  rc=$(did_call i-app-first "$ADA_NUMBER" 3000); r=$(hear ada)
  check "the browser answers first: the desk phone stops ringing (a CANCEL)" "$rc/$(field "$r" state)/$(cancels ph201)" 0/active/1
  note "the CANCEL's Reason (§12.8 item 11): $($SIPP log ph201 | grep -i -m 1 '^Reason:' || echo none)"
  ask ada hangup > /dev/null
  phone 201 0
fi

if want 5; then
  header "5  transfer"
  phone 201 9000          # Ada's browser must answer these outside calls before her desk phone does (proof 2)
  base=$(channels)
  tell ada answer-next 0
  did_call i-blind "$ADA_NUMBER" 15000 > "$T/b5" &
  r=$(hear ada); tell cy answer-next 0
  t=$(ask ada transfer 203); rc=$(hear cy)
  check "Ada answers an outside call and transfers it blind to cy (203): it lands there" "$(field "$r" state)/$(field "$t" reason)/$(field "$rc" state)" active/transferred/active
  ask cy hangup > /dev/null; wait $!
  tell ada answer-next 0
  did_call i-attended "$ADA_NUMBER" 20000 > "$T/a5" &
  r=$(hear ada); tell cy answer-next 0
  t=$(ask ada attend 203); rc=$(hear cy)
  check "Ada consults cy (203), then completes the attended transfer" "$(field "$r" state)/$(field "$t" ok)/$(field "$rc" state)" active/True/active
  ask cy hangup > /dev/null; wait $!; sleep 2
  check "nothing left in show channels" "$(channels)" "$base"
  phone 201 0
fi

if want 6; then
  header "6  park and pickup"
  phone 201 9000          # as in 5
  tell ada answer-next 0
  did_call i-park "$ADA_NUMBER" 25000 speak > "$T/p6" & local_park=$!
  r=$(hear ada); p=$(ask ada park)
  slot=$(field "$p" slot) gslot=$(field "$p" slot)
  if [ -z "$slot" ]; then
    slot=$(S "fs_cli -x 'valet_info park@$DOMAIN'" | python3 -c 'import re,sys; k=re.findall(r">\s*\*?(\d{1,4})\s*</extension>", sys.stdin.read()); print(k[0] if len(k) == 1 else "")')
    note "the gateway gave no slot; valet_info says ${slot:-none} (used for the pickup only)"
  fi
  check "Ada parks an outside call: parked, and one slot found (the gateway's or valet_info's)" "$(field "$p" reason)/$([ -n "$slot" ] && echo slot)" parked/slot
  # L2 #6's "slot reported" is the gateway's slot reaching the device: it tells FreeSWITCH's bye of the parked leg at once and the slot in
  # the park's ack after it, and the device's call waits for the ack (docs/A1-PLAN.md §12.7 as built). Were it red, the pickup below would
  # still run, from valet_info.
  check "  the gateway reported the slot to the device (L2 #6)" "$([ -n "$gslot" ] && echo reported)" reported
  if [ -n "$slot" ]; then
    r=$(ask cy pickup "$slot"); m=$(ask cy measure 4); ask cy hangup > /dev/null
    check "cy picks up slot $slot: audio (the caller's tone)" "$(field "$r" state)/$(audible "$m")" active/yes
  fi
  wait "$local_park"   # only the call above: a bare wait would also wait for the serving devices, which never end
  phone 201 0
fi

if want 7; then
  header "7  sign-out within seconds"
  # Each try: a new device for Cy (203; paired by code, or enrolled with $A1_SELF_TOKEN for the self route), connected with --keep-key (so a
  # reconnect shows the gateway's 4410), its contact registered at the apps profile, on a call to the desk phone 201. Then `mark` at the
  # device, right before the API call, and the sign-out through one route.
  # Measured from the mark: signed_out/4410 at the device (the page's clock); the device's registration gone from the apps profile and the
  # desk phone's BYE (this machine's clock from the same moment, by polling over ssh: an upper bound). The system's path starts Python on
  # LXC 800 first and revokes on a go sent after the mark, so ssh, docker exec and Python's start are never in the time.
  TRIES=${A1_SIGNOUT_TRIES:-20}; : > "$T/signout.ms"; : > "$T/unreg.ms"; : > "$T/bye.ms"
  ROUTES=(); [ -z "${A1_SELF_TOKEN:-}" ] || ROUTES+=(self); [ -z "${A1_ADMIN_TOKEN:-}" ] || ROUTES+=(admin); [ ${#ROUTES[@]} -gt 0 ] || ROUTES=(system)
  # signout <device name> <device id> <route>: the mark, then the sign-out; SIGNOUT_T0 is this machine's clock at the mark.
  signout() {
    local n=$1 id=$2 route=$3 token url code go
    REVOKE_PID=''
    if [ "$route" = system ]; then        # app/gateway/sync.py revoke, bump, push: what the routes' hooks do
      rm -f "$T/go" "$T/revoke.out"; mkfifo "$T/go"
      ssh lxc800 "$DEVSTACK exec -T api python -c 'import sys, uuid
from sqlalchemy import select
from app.db import SystemSession
from app.gateway import sync
from app.models import AppDevice
with SystemSession() as s:
    s.connection()
    print(\"ready\", flush=True)
    sys.stdin.readline()
    d = s.execute(select(AppDevice).where(AppDevice.id == uuid.UUID(sys.argv[1]), AppDevice.revoked_at.is_(None)).with_for_update()).scalar_one()
    ps = sync.revoke(s, [d], \"revoked\", \"prove-apps.sh (A1)\", \"platform\")
    sync.bump_all(s, ps)
    s.commit()
    for p in ps:
        sync.push(s, p)
print(\"done\", flush=True)
' $id" < "$T/go" > "$T/revoke.out" 2>&1 &
      REVOKE_PID=$!
      exec {go}>"$T/go"
      for _ in $(seq 1 600); do grep -qx ready "$T/revoke.out" 2>/dev/null && break; kill -0 "$REVOKE_PID" 2>/dev/null || break; sleep 0.1; done
      if ! grep -qx ready "$T/revoke.out" 2>/dev/null; then exec {go}>&-; wait "$REVOKE_PID"; return 1; fi
      ask "$n" mark > /dev/null; SIGNOUT_T0=$(date +%s%N)
      echo go >&"$go"; exec {go}>&-
      return 0
    fi
    if [ "$route" = self ]; then token=$A1_SELF_TOKEN url="http://10.10.0.80:8113/me/devices/$id"
    else token=$A1_ADMIN_TOKEN url="http://10.10.0.80:8113/tenants/$ORG/devices/$id"; fi
    (umask 077; printf 'Authorization: Bearer %s\n' "$token" > "$T/auth")     # a 0600 file, never a command line
    ask "$n" mark > /dev/null; SIGNOUT_T0=$(date +%s%N)
    code=$(curl -s -o /dev/null -w '%{http_code}' -X DELETE -H @"$T/auth" "$url"); rm -f "$T/auth"
    [ "$code" = 200 ]
  }
  since_t0() { echo $(( ($(date +%s%N) - SIGNOUT_T0) / 1000000 )); }
  fresh_phones
  for i in $(seq 1 "$TRIES"); do
    n=so$i route=${ROUTES[$(( (i - 1) % ${#ROUTES[@]} ))]}
    if [ "$route" = self ]; then     # PhotonID's way in, so the device is Cy's person's (a device paired by code belongs to no person)
      r=$(printf '%s\n' "$A1_SELF_TOKEN" | D $n --again enroll "$ORG" u-cy | tail -n 1)
    else
      r=$(manage pairing-code "$ORG" u-cy | D $n --again pair | tail -n 1)
    fi
    id=$(field "$r" device_id); hex=${id//-/}
    [ -n "$id" ] || { check "sign-out try $i: the device pairs" no yes; continue; }
    serve $n --keep-key
    if [ "$(field "$(ask $n start)" state)" != ready ]; then check "sign-out try $i: the device connects" no yes; unserve $n; D $n forget > /dev/null; continue; fi
    for _ in $(seq 1 20); do [ "$(registered "$hex")" = 1 ] && break; sleep 0.5; done
    c=$(ask $n call 201); reg=$(registered "$hex")
    if [ "$reg/$(field "$c" state)" != 1/active ]; then
      check "sign-out try $i: registered at the apps profile, on a call to 201" "$reg/$(field "$c" state)" 1/active
      ask $n hangup > /dev/null; unserve $n; D $n forget > /dev/null; continue
    fi
    b0=$(byes ph201)
    if ! signout $n "$id" "$route"; then
      check "sign-out try $i: the $route route took the sign-out" no yes
      [ "$route" != system ] || tail -n 3 "$T/revoke.out" 2>/dev/null | sed 's/^/      /'
      ask $n hangup > /dev/null; unserve $n; D $n forget > /dev/null; continue
    fi
    w=$(ask $n wait-signed-out 30)
    [ "$(field "$w" ok)/$(field "$w" from)" = "True/the mark" ] && echo "$(field "$w" ms) $route" >> "$T/signout.ms"
    unreg='' bye=''
    for _ in $(seq 1 60); do
      [ -n "$unreg" ] || [ "$(registered "$hex")" != 0 ] || unreg=$(since_t0)
      [ -n "$bye" ] || [ "$(byes ph201)" -le "$b0" ] || bye=$(since_t0)
      [ -n "$unreg" ] && [ -n "$bye" ] && break
      sleep 0.2
    done
    [ -z "$unreg" ] || echo "$unreg $route" >> "$T/unreg.ms"
    [ -z "$bye" ] || echo "$bye $route" >> "$T/bye.ms"
    if [ -n "$REVOKE_PID" ]; then wait "$REVOKE_PID"; grep -qx done "$T/revoke.out" || check "sign-out try $i: the system's path revoked and pushed" no yes; fi
    ask $n stop > /dev/null
    again=$(ask $n start)
    [ "$i" != 1 ] || check "  the signed-out device connects again: refused (signed_out, 4410)" "$(field "$again" state)" signed_out
    unserve $n; D $n forget > /dev/null
  done
  for what in "signout:signed_out/4410 at the device" "unreg:its registration gone from the apps profile" "bye:the desk phone's BYE for the call up"; do
    read -r count p95ms worst < <(p95 "$T/${what%%:*}.ms")
    by=$(for r in "${ROUTES[@]}"; do grep " $r$" "$T/${what%%:*}.ms" > "$T/route.ms"; read -r c q _ < <(p95 "$T/route.ms"); printf '%s p95 %s ms over %s; ' "$r" "$q" "$c"; done)
    note "${what#*:}: p95 $p95ms ms, worst $worst ms, over $count of $TRIES tries (${by%; })"
    check "${what#*:}: p95 under 5 s over every try" "$count/$( [ "$p95ms" -ge 0 ] && [ "$p95ms" -lt 5000 ] && echo under)" "$TRIES/under"
  done
  [ -n "${A1_SELF_TOKEN:-}" ] || note "by hand: the self route (DELETE /me/devices/{id}); A1_SELF_TOKEN (a dev Zitadel token for Cy's person) runs it here"
  [ -n "${A1_ADMIN_TOKEN:-}" ] || note "by hand: the admin route (DELETE /tenants/{org}/devices/{id}); A1_ADMIN_TOKEN (the A1 admin's) runs it here"
fi

if want 8; then
  header "8  vox-api stopped"
  ssh lxc800 "$DEVSTACK stop api" > /dev/null 2>&1
  r=$(ask cy call 201); ask cy hangup > /dev/null
  check "the dev API stopped: cy calls the desk phone 201" "$(field "$r" state)" active
  tell cy answer-next 0; rc=$(desk_call o8 201 203 3000); r=$(hear cy)
  check "  and the desk phone calls cy" "$(field "$r" state)/$rc" active/0
  S "systemctl restart vox-gateway"
  for _ in $(seq 1 30); do [ "$(field "$(ask cy status)" state)" = ready ] && break; sleep 1; done
  r=$(ask cy call 201); ask cy hangup > /dev/null
  check "the gateway restarted with the API still down: it serves from disk, cy calls 201" "$(field "$r" state)" active
  ssh lxc800 "$DEVSTACK start api" > /dev/null 2>&1
  for n in ada bob dee; do for _ in $(seq 1 30); do [ "$(field "$(ask $n status)" state)" = ready ] && break; sleep 1; done; done
  # Every later "not rung" means something only for a device that is back (no-ring also checks it was ready throughout).
  for n in ada bob cy dee; do check "  $n is connected again after the gateway's restart" "$(field "$(ask $n status)" state)" ready; done
fi

if want 9; then
  header "9  where calls ring"
  fresh_phones
  tell bob answer-next 0; rc=$(desk_call o9 201 202 3000); r=$(hear bob)
  check "201 calls Bob (202, the app only): his browser answers, his desk phone is silent" "$(field "$r" state)/$rc/$(invites ph202)" active/0/0
  fresh_phones
  tell bob answer-next 0; rc=$(did_call i-group "$GROUP_NUMBER" 3000); r=$(hear bob)
  note "recorded (docs/A1-PLAN.md §9.6's open item): through the ring group, Bob's desk phone got $(invites ph202) INVITE(s); his browser: $(field "$r" state)"
  fresh_phones
  since=$(S date +%s); bobid=$(field "$(ask bob info)" device_id)
  tell bob no-ring 8; rc=$(desk_call o9p 204 250 3000); r=$(hear bob 20)
  note "recorded: the page 250 reached Bob's desk phone $(invites ph202) time(s); his browser rang: $(field "$r" rang), ready throughout:" \
       "$(field "$r" ready_throughout); the gateway's 480s to it: $(refused480 "$bobid" "$since") (D16)"
  unserve bob
  note "Bob's tab is closed; waiting 65 s for the gateway's 60 s grace (D12)"; sleep 65
  fresh_phones
  rc=$(desk_call o9vm 201 202 4000)
  check "Bob's tab closed: 201's call to 202 goes to his voicemail, his desk phone silent" "$rc/$(invites ph202)" 0/0
  rc=$(desk_call o9eve 201 205 4000)
  check "Eve (205, the app only, at the annex that hangs up unreachable calls): not answered" "$( [ "$rc" != 0 ] && echo unanswered)" unanswered
  serve bob; ask bob start > /dev/null
  fresh_phones
  tell dee no-ring 8; rc=$(desk_call o9dee 201 204 3000); r=$(hear dee 20)
  check "201 calls Dee (204, the desk only): her desk phone answers, her browser is not rung (and was ready throughout)" \
    "$rc/$(invites ph204)/$(field "$r" rang)/$(field "$r" ready_throughout)" 0/1/False/True
fi

if want 10; then
  header "10 a page"
  fresh_phones
  since=$(S date +%s); adaid=$(field "$(ask ada info)" device_id)
  tell ada no-ring 8; rc=$(desk_call o10 204 250 3000); r=$(hear ada 20)
  check "204 pages 250 (Ada, Bob, Dee): Ada's browser is not rung (and was ready throughout), her desk phone is paged" \
    "$(field "$r" rang)/$(field "$r" ready_throughout)/$(invites ph201)" False/True/1
  check "  the gateway answered the page to Ada's browser 480 (auto_answer_refused in its log, D16)" \
    "$( [ "$(refused480 "$adaid" "$since")" -ge 1 ] 2>/dev/null && echo counted)" counted
fi

if want 11; then
  header "11 relay only (coturn on CT 610)"
  unserve cy
  for tr in udp tcp tls; do
    r=$(D cy --relay=$tr call '*9196' then measure 5 then hangup | python3 -c 'import json,sys; ls=[json.loads(l) for l in sys.stdin if l.startswith("{")]; m=[l for l in ls if l.get("cmd")=="measure"]; print(json.dumps(m[0] if m else {}))')
    check "the echo through TURN over $tr only: a relay candidate, audio back" "$(field "$r" path.local)/$(field "$r" path.relay_protocol)/$(audible "$r")" relay/$tr/yes
  done
  note "by hand (L2 #11): an allocation toward 10.10.0.80 is refused (turnutils_uclient from LXC 800 with -e 10.10.0.80)"
  serve cy; ask cy start > /dev/null
fi

if want 12; then
  header "12 the gateway's refusals"
  unserve cy
  for kind in replay other-key wrong-host; do
    r=$(D cy probe $kind | tail -n 1)
    check "a connect by $kind: closed 4401, never ready" "$(field "$r" close_code)/$(field "$r" got_ready)" 4401/False
  done
  r=$(D cy probe good | tail -n 1)
  check "a good connect: ready" "$(field "$r" got_ready)" True
  serve cy; ask cy start > /dev/null
fi

if want 13; then
  header "13 call classes from the browser"
  for n in 9005550100 01133123456789; do
    fresh_phones
    r=$(ask cy call $n); ask cy hangup > /dev/null
    check "cy dials $n: refused by the engine, nothing reached the upstream" "$(field "$r" state)/$(invites up)" ended/0
  done
  fresh_phones
  phone 201 9000          # Ada's browser must have the call first (proof 2), or "refused" proves nothing
  tell ada answer-next 0
  did_call i13 "$ADA_NUMBER" 12000 > "$T/c13" &
  r=$(hear ada); t=$(ask ada transfer 9005550100)
  check "Ada transfers a call to a premium number: refused (the transferor's class), nothing at the upstream for it" \
    "$(field "$r" state)/$(field "$t" ok)/$($SIPP log up | grep -c '^INVITE sip:+19005550100@')" "active/False/0"
  ask ada hangup > /dev/null; wait $!; phone 201 0
fi

if want 14; then header "14 [by hand] limit_max with a desk phone and three browsers; an ICE restart after a forced network drop (recorded as found)"; fi
if want 15; then header "15 [by hand, P10] the web softphone against the real gateway (dev web on localhost:5183), screenshots"; fi

if want 16; then
  header "16 operational"
  r=$(ask cy call '*9196')
  [ "$(field "$r" state)" = active ] || check "a call up for the restart" no yes
  # install.sh needs a built binary (gateway/bin/vox-gateway, git-ignored); one built from this checkout differs from the running gateway
  # whenever its commit does, so the install really swaps and restarts.
  [ -x gateway/bin/vox-gateway ] || gateway/scripts/build.sh > /dev/null
  gateway/install.sh "$STAGING" $STAGING_KEY --when-idle=3m > "$T/install.out" 2>&1 &
  inst=$!
  sleep 20
  check "install.sh --when-idle waits while a call is up" "$(grep -c 'waiting for the gateway to be idle' "$T/install.out")/$(kill -0 $inst 2>/dev/null && echo running)" "1/running"
  ask cy hangup > /dev/null
  wait $inst; rc=$?
  check "  and restarts once the call ended" "$rc/$(grep -c 'ok    vox-gateway is active' "$T/install.out")" 0/1
  # install.sh keeps vox-gateway.prev when it installs the build that runs (as here, normally), so say what a --rollback would put back.
  note "now: $(S 'cd /opt/vox-gateway; for b in vox-gateway vox-gateway.prev; do if [ -x $b ]; then echo "$b $(./$b -version), sha256 $(sha256sum $b | cut -c1-16)"; else echo "$b none"; fi; done' | paste -sd ';' | sed 's/;/; /')"
  note "by hand: SIGTERM drain; gateway/install.sh --rollback (it proves something only while vox-gateway.prev is another build: install one" \
       "with --binary first); manage set-gateway staging off (signs every device out); the swarm"
fi
exit $((fail > 0))
