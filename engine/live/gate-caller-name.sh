#!/usr/bin/env bash
# A caller's own name may not add settings to a call (attack test, 2026-12-23): FusionPBX's follow-me, page and ring group scripts put what the caller
# sends as name and number into a dial string as it is, so a quote and a comma in it end the name and start a setting of the caller's choice, and
# FreeSWITCH has settings that run a command. The fix cleans these texts where they are read; the change per file: engine/live/caller-name/*.patch.
# Runs ON the engine, as root, also while calls are up: nothing is restarted, a call in progress keeps the script it started with.
#   gate-caller-name.sh check   read only: which version of the three scripts lies in each of the two places, and whether FreeSWITCH can load them
#   gate-caller-name.sh apply   only when all six files are exactly the known ones: a backup, then each file replaced in one step
#   gate-caller-name.sh back    the six originals again, from the backup, with their owner, mode and time
# The two places: the folder FreeSWITCH runs, and FusionPBX's own copy, which an upgrade of FusionPBX puts over the first one. An upgrade brings the
# originals back: run check after every one.
set -euo pipefail
CMD=${1:-}; [[ "$CMD" =~ ^(check|apply|back)$ ]] && [ $# = 1 ] || { echo "usage: gate-caller-name.sh check | apply | back" >&2; exit 2; }
RUNS=${SWITCH_SCRIPTS:-/usr/share/freeswitch/scripts} COPY=${FUSIONPBX:-/var/www/fusionpbx}/app/switch/resources/scripts KEEP=${PHOTON_CHANGES:-/root/photon-changes}
FILES="page.lua app/follow_me/index.lua app/ring_groups/index.lua"
# <file> <its sum in FusionPBX 5.5.12> <its sum with the fix>. Ring groups twice: the live engine's of 2026-04-08, and staging's of 2026-07-14.
KNOWN="page.lua dc785d2cea5708b3535f51012077b86aaa0056b2341ced85108f997dd8b0b562 0c38d41796831a45b250e83d5772c58a9d3a976e5f74805047724a093cb96936
app/follow_me/index.lua 11c7207e17c5b621b05813da17791495777cad7ae25c505b4cf4727315dc09f4 78da8ed09caf86e6136f7ca69fae838044d9055a33cac9479e102fac236a4aa7
app/ring_groups/index.lua e6679877d630afebc902765e9f613ef3e6091479e18e654cb40cd5be530f2d9d 194c67bf2476b3f82fb803280bfeba38c229b64ca957abd0fdd36c9ed836a08a
app/ring_groups/index.lua 8eb9d115654b942e93afdb0ba9a7665d4d42baeb7cef48ce4ada0f0e1a83d1a3 bc83005124eec95031e1a856ea59747b414a3c74cdf99b428f99071100d8c2aa"
sum() { sha256sum "$1" 2> /dev/null | cut -c1-64; }
place() { [ "$1" = runs ] && echo "$RUNS" || echo "$COPY"; }
fixed_of() { awk -v f="$1" -v s="$2" '$1 == f && $2 == s {print $3}' <<<"$KNOWN"; }            # an original's sum -> its sum with the fix
state() {       # <folder> <file>: original, fixed or unknown
  local s; s=$(sum "$1/$2") || true
  awk -v f="$2" -v s="$s" '$1 == f && $2 == s {r = "original"} $1 == f && $3 == s {r = "fixed"} END {print r ? r : "unknown"}' <<<"$KNOWN"
}
say() {         # one line per file; exit 0 when nothing is unknown
  local d f st bad=0
  for d in "$RUNS" "$COPY"; do for f in $FILES; do
    st=$(state "$d" "$f")
    case $st in original) st="ok    original" ;; fixed) st="ok    fixed   " ;; *) st="FAIL  not known"; bad=1 ;; esac
    echo "$st  $( (sum "$d/$f" || true) | cut -c1-16)  $d/$f"
  done; done
  return $bad
}
all() { local d f; for d in "$RUNS" "$COPY"; do for f in $FILES; do [ "$(state "$d" "$f")" = "$1" ] || return 1; done; done; }
put() {         # <new file> <the file it replaces> <the sum it must have> <whose owner and mode>: beside it first, then one rename
  local beside="${2:?}.photon-new"
  cp --remove-destination --preserve=timestamps "$1" "$beside"
  chown --reference="$4" "$beside"; chmod --reference="$4" "$beside"
  [ "$(sum "$beside")" = "$3" ] || { echo "FAIL  the copy beside $2 is not what it should be" >&2; return 1; }
  sync "$beside"; mv -f "$beside" "$2"
}
loads() { [ "$(fs_cli -x "lua ~stream:write(type((loadfile('$1'))))" 2> /dev/null | tr -d '\n')" = function ]; }
fix() {         # <original> <out>: the fix, as exact replacements; the sum afterward says whether it is right
  python3 -I - "$1" "$2" <<'PY'
import sys
FUNCS = '''--Photon, 2026-12-23: whoever calls chooses these texts, and they go into dial strings, where a quote, "=", bracket, colon or line break adds settings to
--the outgoing leg. A name keeps letters (accented too), digits, spaces and .,+_*&#()- and loses its '; anything else becomes a space. A number keeps less
	local function clean_name(s)
		s = s and s:gsub("'", ""):gsub("[^0-9A-Za-z\\128-\\255 .,+_*&#()%-]", " ");
		return s and #s > 80 and s:sub(1, 80):gsub("[\\192-\\255][\\128-\\191]*$", "") or s;
	end
	local function clean_number(s)
		return s and s:gsub("[^0-9A-Za-z+*#._%-]", ""):sub(1, 40);
	end

'''
s = open(sys.argv[1], newline="", encoding="utf-8").read()


def once(a, b):
    global s
    if s.count(a) != 1:
        sys.exit(f"this is not the script it should be: {a!r} is there {s.count(a)} times")
    s = s.replace(a, b)


if sys.argv[1].endswith("page.lua"):
    a = "--make sure the session is ready\nif ( session:ready() ) then\n"
    once(a, FUNCS + a)
    a = "\t\t\t\tcaller_id_number = effective_caller_id_number;\n\t\t\tend\n"
    once(a, a + "\n\t\t\tcaller_id_name = clean_name(caller_id_name);\n\t\t\tcaller_id_number = clean_number(caller_id_number);\n")
    a = '\t\t\talert_info = session:getVariable("alert_info");\n'                                  # FreeSWITCH fills it from the Alert-Info header of the phone that pages
    once(a, a + '\t\t\tif (alert_info) then alert_info = alert_info:gsub("[^0-9A-Za-z ._&#()<>;:/=@?%-]", ""):gsub(":_:", " "); end\n')
else:
    a = "--get the variables\n\tif (session:ready()) then\n"
    once(a, FUNCS + a)
    read = {v: v for v in ("caller_id_name", "caller_id_number", "outbound_caller_id_name", "outbound_caller_id_number", "sip_to_user")}
    if "ring_groups" in sys.argv[1]:
        read.update({v: v for v in ("sip_from_user", "effective_caller_id_name", "effective_caller_id_number", "sip_h_caller_destination")},
                    original_caller_id_number="caller_id_number")
    for var, of in read.items():
        clean = "clean_name" if var.endswith("_name") else "clean_number"
        once(f'\t\t{var} = session:getVariable("{of}")', f'\t\t{var} = {clean}(session:getVariable("{of}"))')
open(sys.argv[2], "w", newline="", encoding="utf-8").write(s)
PY
}
case "$CMD" in
  check)
    say || { echo "STOP  a file that is not known: apply and back would change nothing. Send the sums above"; exit 1; }
    if all original; then echo "NOT FIXED: a caller's name can still add settings. apply can run"
    elif all fixed; then echo "FIXED in both places"
    else echo "STOP  only part of the files has the fix"; exit 1; fi
    in=$(fs_cli -x 'global_getvar script_dir' 2> /dev/null | tr -d '\n' || true)
    [ "$in" = "$RUNS" ] && echo "ok    FreeSWITCH runs the scripts in $RUNS" || { echo "FAIL  FreeSWITCH says its scripts are in '${in:-no answer}', not in $RUNS"; exit 1; }
    for f in $FILES; do                                                                          # it reads the file as a script and does not run it
      loads "$RUNS/$f" || { echo "FAIL  FreeSWITCH can't load $f"; exit 1; }
    done; echo "ok    FreeSWITCH can load all three" ;;
  apply)
    say || { echo "STOP  a file that is not known: nothing was changed" >&2; exit 1; }
    if all fixed; then echo "already there: nothing to do"; exit 0; fi
    all original || { echo "STOP  only part of the files has the fix: nothing was changed (back first)" >&2; exit 1; }
    mkdir -p -m 700 "$KEEP"; B=$(mktemp -d "$KEEP/caller-name-$(date -u +%Y%m%dT%H%M%SZ)-XXX")
    LUAC=$(command -v luac5.2 || command -v luac || true); echo "luac: ${LUAC:-not here, so only the sums are checked}"
    for p in runs copy; do for f in $FILES; do                                                    # everything is made and checked before anything is replaced
      D=$(place $p); mkdir -p "$B/$p/$(dirname "$f")" "$B/new/$p/$(dirname "$f")"
      cp -p "$D/$f" "$B/$p/$f"; cmp -s "$D/$f" "$B/$p/$f"
      fix "$B/$p/$f" "$B/new/$p/$f"
      want=$(fixed_of "$f" "$(sum "$B/$p/$f")")
      [ -n "$want" ] && [ "$(sum "$B/new/$p/$f")" = "$want" ] || { echo "STOP  the fix does not come out as it should for $f: nothing was changed" >&2; exit 1; }
      [ -z "$LUAC" ] || "$LUAC" -p "$B/new/$p/$f" || { echo "STOP  $f would not load: nothing was changed" >&2; exit 1; }
    done; done
    for f in $FILES; do                                                                           # FreeSWITCH's own Lua reads each new file (a copy beside the old one) before any is used
      N="$RUNS/$f.photon-new"; cp --remove-destination "$B/new/runs/$f" "$N"; chown --reference="$RUNS/$f" "$N"; chmod --reference="$RUNS/$f" "$N"
      loads "$N" || { rm -f "$N"; echo "STOP  FreeSWITCH can't load the new $f, or did not answer: nothing was changed" >&2; exit 1; }
      rm -f "$N"
    done; echo "ok    FreeSWITCH can load the new files"
    sync; touch "$B/complete"; echo "backup: $B"
    undo() {
      echo "FAIL  stopped in the middle: the originals are put back" >&2
      for p in runs copy; do for f in $FILES; do
        D=$(place $p); if [ "$(state "$D" "$f")" = fixed ]; then put "$B/$p/$f" "$D/$f" "$(sum "$B/$p/$f")" "$B/$p/$f" || true; fi
      done; done
      say || true
    }
    trap undo EXIT
    for p in runs copy; do for f in $FILES; do
      D=$(place $p); [ "$(sum "$D/$f")" = "$(sum "$B/$p/$f")" ] || { echo "STOP  $D/$f changed just now" >&2; exit 1; }
      put "$B/new/$p/$f" "$D/$f" "$(sum "$B/new/$p/$f")" "$B/$p/$f"
    done; done
    all fixed || exit 1
    trap - EXIT
    say; echo "FIXED in both places. The next call uses it; nothing was restarted" ;;
  back)
    say || { echo "STOP  a file that is not known: nothing was changed" >&2; exit 1; }
    if all original; then echo "the originals are there already: nothing to do"; exit 0; fi
    B=""; for d in "$KEEP"/caller-name-*/; do if [ -e "$d/complete" ]; then B=${d%/}; fi; done
    [ -n "$B" ] || { echo "STOP  no backup in $KEEP" >&2; exit 1; }
    for p in runs copy; do for f in $FILES; do
      [ -n "$(fixed_of "$f" "$(sum "$B/$p/$f")")" ] || { echo "STOP  $B/$p/$f is not an original: nothing was changed" >&2; exit 1; }
    done; done
    echo "from: $B"
    for p in runs copy; do for f in $FILES; do put "$B/$p/$f" "$(place $p)/$f" "$(sum "$B/$p/$f")" "$B/$p/$f"; done; done
    say; all original; echo "NOT FIXED: the originals are back in both places. Nothing was restarted" ;;
esac
