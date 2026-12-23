#!/usr/bin/env bash
# PhotonVox's write role may not put a command into the engine (December audit 2026-12-22, VOX-B-16; engine/live/gate-rw-commands.sql says what is
# refused and what is not). Runs ON the engine, from /root/photon-changes with the .sql beside it, after gate-rw-scope.sh. Run on staging on
# 2026-12-23 with the live engine's roles (then taken back: staging has no such role); on CT 600 with Connor's go.
#   gate-rw-commands.sh check   read-only in effect: the rules tried, in a transaction that is rolled back, on every row of every domain PhotonVox
#                               manages. A row that is refused could not be put back by a publish: none may be there
#   gate-rw-commands.sh apply   check, then the rules in one transaction, then verify
#   gate-rw-commands.sh verify  read-only in effect: as photonvox_rw, rolled back, what it may and may not write
#   gate-rw-commands.sh undo    the triggers and functions gone
# No restart, no call is touched. A publish that breaks a rule fails as a whole, before anything of it is on the engine.
set -euo pipefail
cd "${PHOTON_CHANGES:-/root/photon-changes}"
pg() { ( cd / && runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 "$@" ); }
NINE="v_extensions v_voicemails v_destinations v_ivr_menus v_ivr_menu_options v_ring_groups v_ring_group_destinations v_dialplans v_dialplan_details"
there() { pg -c "select count(*) from pg_trigger where tgname = 'photonvox_no_commands' and tgenabled <> 'D'"; }
refused() {     # every managed row the rules would refuse: table, id, reason. The .sql unless it is applied already
  { echo "begin;"; [ "$(there)" != 0 ] || cat gate-rw-commands.sql
    for t in $NINE; do
      echo "select '$t ' || coalesce(to_jsonb(t) ->> 'dialplan_name', to_jsonb(t) ->> 'dialplan_uuid', to_jsonb(t) ->> 'extension', to_jsonb(t) ->> 'domain_uuid') || ': ' || photonvox_row_runs('$t', to_jsonb(t), null)
              from $t t where domain_uuid in (select domain_uuid from photonvox_managed_domain) and photonvox_row_runs('$t', to_jsonb(t), null) is not null;"
    done; echo "rollback;"; } | pg -f -
}
check() {
  local out n; out=$(refused); n=$(grep -c . <<<"$out" || true)
  echo "rows of managed domains looked at: $(pg -c "select $(for t in $NINE; do printf '(select count(*) from %s where domain_uuid in (select domain_uuid from photonvox_managed_domain)) + ' "$t"; done) 0")"
  [ "$n" = 0 ] && echo "ok    none of them is refused" || { echo "$out"; echo "FAIL  $n row(s) would be refused: a publish could not write them back"; return 1; }
}
verify() {
  local bad=0 D; D=$(pg -c "select domain_uuid from photonvox_managed_domain order by added_at limit 1")
  try() {       # <what> <refused|allowed> <sql>
    local got; got=$(pg -c "begin" -c "set local role photonvox_rw" -c "$3" -c "rollback" 2>&1 > /dev/null || true)
    case "$2:$got" in
      allowed:) echo "ok    $1: allowed" ;;
      refused:*"photonvox_rw may not write this"*) echo "ok    $1: refused" ;;
      *) echo "FAIL  $1: should be $2 ($(head -c 160 <<<"${got:-it was allowed}" | tr '\n' ' '))"; bad=1 ;;
    esac
  }
  local ctx="(select domain_name from v_domains where domain_uuid = '$D')"
  plan() { echo "insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_context, dialplan_name, dialplan_xml) values (gen_random_uuid(), '$D', $ctx, 'x', '<extension name=\"x\"><condition field=\"destination_number\" expression=\"^x\$\">$1</condition></extension>')"; }
  try "a transfer" allowed "$(plan '<action application="transfer" data="100 XML x"/>')"
  try "FusionPBX's ring groups" allowed "$(plan '<action application="lua" data="app.lua ring_groups"/>')"
  try "a name with the word System" allowed "$(plan '<action application="set" data="effective_caller_id_name=Sound System"/>')"
  try "system" refused "$(plan '<action application="system" data="true"/>')"
  try "another Lua script" refused "$(plan '<action application="lua" data="~os.exit()"/>')"
  try "system inside a variable" refused "$(plan '<action application="set" data="x=${system true}"/>')"
  try "system when a call is answered" refused "$(plan '<action application="set" data="api_on_answer=system true"/>')"
  try "an extension's dial string with a command" refused "insert into v_extensions (extension_uuid, domain_uuid, extension, dial_string) values (gen_random_uuid(), '$D', 'x', '{execute_on_answer=system true}user/1')"
  echo "triggers: $(there) (9)"; [ "$(there)" = 9 ] || bad=1
  [ $bad = 0 ]
}
case "${1:-}" in
  check) check ;;
  apply)
    [ "$(pg -c "select count(*) from pg_class where relname = 'photonvox_managed_domain'")" = 1 ] || { echo "gate-rw-scope.sh is not applied: nothing changed" >&2; exit 1; }
    [ "$(there)" = 0 ] || { echo "already applied (undo first): nothing changed" >&2; exit 1; }
    check || { echo "nothing was changed" >&2; exit 1; }
    pg --single-transaction -f - < gate-rw-commands.sql
    verify ;;
  verify) verify ;;
  undo)
    { echo "set client_min_messages = warning; begin;"; for t in $NINE; do echo "drop trigger if exists photonvox_no_commands on $t;"; done
      echo "drop function if exists photonvox_no_commands(), photonvox_row_runs(text, jsonb, jsonb), photonvox_runs(text, text), photonvox_expands(text), photonvox_run_words(); commit;"; } | pg -f -
    echo "removed: triggers left $(there)" ;;
  *) echo "usage: gate-rw-commands.sh check | apply | verify | undo" >&2; exit 2 ;;
esac
