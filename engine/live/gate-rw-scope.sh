#!/usr/bin/env bash
# PhotonVox's write role held to its own domains, and allowed to add new ones (audit VOX-B-1; engine/live/gate-rw-scope.sql). Runs ON CT 600,
# from /root/photon-changes, after gate-rw.sh (photonvox_rw exists). The exact commands, each needing Connor's go, are in docs/DEPLOY.md
# ("The write role, held to its own domains").
#   gate-rw-scope.sh check  <domain name>   read-only: the roles, the ten tables' owners and row security, who logs in, the domain's id
#   gate-rw-scope.sh apply  <domain name>   gate-rw-scope.sql in one transaction (the domain listed as adopted), then verify
#   gate-rw-scope.sh verify <domain name>   read-only in effect: as photonvox_rw, inside transactions that are rolled back, what it may and may
#                                           not do (nothing is kept, whatever the result)
#   gate-rw-scope.sh undo                   the policies, row security, the v_domains grants and the list removed, in one transaction
# No restart, no pg_hba change: the role and its login are gate-rw.sh's.
set -euo pipefail
cd "${PHOTON_CHANGES:-/root/photon-changes}"
pg() { ( cd / && runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 "$@" ); }
TEN="v_domains v_extensions v_voicemails v_destinations v_ivr_menus v_ivr_menu_options v_ring_groups v_ring_group_destinations v_dialplans v_dialplan_details"
NINE=${TEN#v_domains }
domain_uuid() { pg -c "select domain_uuid from v_domains where domain_name = '$1'"; }
list() { echo "$1" | sed "s/[a-z_]*/'&'/g; s/ /,/g"; }
# One test as photonvox_rw: its SQL inside a transaction that is always rolled back; prints "ok" or the error's first words.
as_rw() { pg -c "begin" -c "set local role photonvox_rw" -c "$1" -c "rollback" > /dev/null 2>"$WORK/err" && echo ok || head -c 120 "$WORK/err" | tr '\n' ' '; }
rows_as_rw() { pg -c "begin" -c "set local role photonvox_rw" -c "with x as ($1 returning 1) select count(*) from x" -c "rollback" 2>&1 | grep -E '^[0-9]+$|ERROR' | head -1; }

verify() {
  local D=$1 bad=0 other new
  ok() { if [[ "$2" == $3 ]]; then echo "ok    $1"; else echo "FAIL  $1 (got $2, wanted $3)"; bad=1; fi; }
  WORK=$(mktemp -d); trap 'rm -rf "$WORK"' RETURN
  other=$(pg -c "select domain_uuid from v_domains where domain_uuid <> '$D' and domain_uuid not in (select domain_uuid from photonvox_managed_domain) limit 1")
  new=$(cat /proc/sys/kernel/random/uuid)
  ok "row security on the ten tables" "$(pg -c "select count(*) from pg_class where relname in ($(list "$TEN")) and relrowsecurity and not relforcerowsecurity")" 10
  ok "the managed list: this domain, adopted" "$(pg -c "select kind from photonvox_managed_domain where domain_uuid = '$D'")" adopted
  ok "photonvox_rw is no superuser (row security applies to it)" "$(pg -c "select rolsuper or rolbypassrls from pg_roles where rolname = 'photonvox_rw'")" f
  ok "FusionPBX's login bypasses it (a superuser)" "$(pg -c "select bool_and(rolsuper or rolbypassrls) from pg_roles where rolname = 'fusionpbx'")" t
  ok "reads every domain as before" "$(pg -c "begin" -c "set local role photonvox_rw" -c "select count(distinct domain_uuid) = (select count(*) from v_domains) from v_domains" -c "rollback" | grep -E '^[tf]$')" t
  ok "  and so does every other role (photonvox_ro here)" "$(pg -c "begin" -c "set local role photonvox_ro" -c "select (select count(*) from v_domains) = $(pg -c "select count(*) from v_domains") and (select count(*) from v_dialplans) = $(pg -c "select count(*) from v_dialplans")" -c "rollback" | grep -E '^[tf]$')" t
  ok "may change a row of its own domain" "$(rows_as_rw "update v_dialplans set dialplan_order = dialplan_order where domain_uuid = '$D'")" "[1-9]*"
  if [ -n "$other" ]; then
    ok "changes no row of another domain" "$(rows_as_rw "update v_extensions set description = description where domain_uuid = '$other'")" 0
    ok "deletes no dial plan of another domain" "$(rows_as_rw "delete from v_dialplans where domain_uuid = '$other'")" 0
    ok "inserts nothing into another domain" "$(as_rw "insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_name) values (gen_random_uuid(), '$other', 'x')")" "*row-level security*"
    ok "may not list an existing domain as one it made" "$(as_rw "insert into photonvox_managed_domain (domain_uuid, kind) values ('$other', 'created')")" "*row-level security*"
  else
    echo "skip  (no other domain on this engine to test against)"
  fi
  ok "changes no global dial plan (no domain)" "$(rows_as_rw "update v_dialplans set dialplan_order = dialplan_order where domain_uuid is null")" 0
  ok "may not list its own domain as made by it" "$(as_rw "insert into photonvox_managed_domain (domain_uuid, kind) values ('$D', 'created')")" "*row-level security*"
  ok "may not list a domain as adopted" "$(as_rw "insert into photonvox_managed_domain (domain_uuid, kind) values ('$new', 'adopted')")" "*row-level security*"
  ok "never updates a domain row" "$(as_rw "update v_domains set domain_description = domain_description where domain_uuid = '$D'")" "*permission denied*"
  ok "never deletes its adopted domain's row" "$(rows_as_rw "delete from v_domains where domain_uuid = '$D'")" 0
  ok "no domain row without listing it first" "$(as_rw "insert into v_domains (domain_uuid, domain_name, domain_enabled) values ('$new', 'scope-check.invalid', true)")" "*row-level security*"
  ok "adds a new domain: list, row, a dial plan, then undoes it (rolled back)" "$(as_rw "insert into photonvox_managed_domain (domain_uuid, kind, note) values ('$new', 'created', 'gate-rw-scope verify');
      insert into v_domains (domain_uuid, domain_name, domain_enabled, domain_description, insert_date) values ('$new', 'scope-check.invalid', true, 'PhotonVox', now());
      insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_context, dialplan_name) values (gen_random_uuid(), '$new', 'scope-check.invalid', 'x');
      delete from v_dialplans where domain_uuid = '$new'; delete from v_domains where domain_uuid = '$new'")" ok
  ok "never a second domain under an existing name" "$(as_rw "insert into photonvox_managed_domain (domain_uuid, kind) values ('$new', 'created');
      insert into v_domains (domain_uuid, domain_name, domain_enabled) values ('$new', upper((select domain_name from v_domains where domain_uuid = '$D')), true)")" "*row-level security*"
  # What runs where: FusionPBX picks dial plans by context and by number, not by domain.
  ok "never a dial plan of its domain in the global context" "$(as_rw "insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_context, dialplan_name) values (gen_random_uuid(), '$D', 'global', 'x')")" "*row-level security*"
  ok "  nor in \${domain_name} (every domain's)" "$(as_rw "insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_context, dialplan_name) values (gen_random_uuid(), '$D', '\${domain_name}', 'x')")" "*row-level security*"
  ok "  nor moved there" "$(as_rw "update v_dialplans set dialplan_context = 'global' where domain_uuid = '$D'")" "*row-level security*"
  ok "  in its own context, it may" "$(as_rw "insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_context, dialplan_name) values (gen_random_uuid(), '$D', (select domain_name from v_domains where domain_uuid = '$D'), 'x')")" ok
  ok "a detail only under a dial plan of its domain (not a global one)" "$(as_rw "insert into v_dialplan_details (dialplan_detail_uuid, domain_uuid, dialplan_uuid) values (gen_random_uuid(), '$D', (select dialplan_uuid from v_dialplans where domain_uuid is null limit 1))")" "*row-level security*"
  ok "  nor under a dial plan that does not exist" "$(as_rw "insert into v_dialplan_details (dialplan_detail_uuid, domain_uuid, dialplan_uuid) values (gen_random_uuid(), '$D', gen_random_uuid())")" "*row-level security*"
  ok "a number only pointing to a dial plan of its domain" "$(as_rw "insert into v_destinations (destination_uuid, domain_uuid, destination_number, dialplan_uuid) values (gen_random_uuid(), '$D', '5550001234', (select dialplan_uuid from v_dialplans where domain_uuid is null limit 1))")" "*row-level security*"
  if [ -n "$other" ]; then
    ok "never a dial plan in another domain's context" "$(as_rw "insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_context, dialplan_name) values (gen_random_uuid(), '$D', (select domain_name from v_domains where domain_uuid = '$other'), 'x')")" "*row-level security*"
    ok "a detail never under another domain's dial plan" "$(as_rw "insert into v_dialplan_details (dialplan_detail_uuid, domain_uuid, dialplan_uuid) values (gen_random_uuid(), '$D', (select dialplan_uuid from v_dialplans where domain_uuid = '$other' limit 1))")" "*row-level security*"
    ok "never a number another domain holds (in any form)" "$(as_rw "reset role; insert into v_destinations (destination_uuid, domain_uuid, destination_number) values (gen_random_uuid(), '$other', '5550009999');
      set local role photonvox_rw; insert into v_destinations (destination_uuid, domain_uuid, destination_prefix, destination_number) values (gen_random_uuid(), '$D', '+1', '555-000-9999')")" "*row-level security*"
    ok "  a number no one holds, it may" "$(as_rw "insert into v_destinations (destination_uuid, domain_uuid, destination_number) values (gen_random_uuid(), '$D', '5550009998')")" ok
  fi
  ok "nothing of the checks was kept" "$(pg -c "select count(*) from v_domains where domain_uuid = '$new'")$(pg -c "select count(*) from photonvox_managed_domain where domain_uuid = '$new'")" 00
  [ $bad = 0 ]
}

case "${1:-}" in
  check)
    D=$(domain_uuid "${2:?domain name}"); echo "domain $2:            ${D:-NOT FOUND}"
    echo "photonvox_rw role:         $(pg -c "select count(*) from pg_roles where rolname = 'photonvox_rw'")"
    echo "the managed list:          $(pg -c "select count(*) from pg_class where relname = 'photonvox_managed_domain'") (0 before apply)"
    echo "tables with row security:  $(pg -c "select coalesce(string_agg(relname, ' '), 'none') from pg_class where relrowsecurity and relname like 'v\_%'")"
    echo "owners of the ten tables:  $(pg -c "select string_agg(distinct tableowner, ' ') from pg_tables where tablename in ($(list "$TEN"))")"
    echo "roles that log in:         $(pg -c "select string_agg(rolname || case when rolsuper then '(superuser)' else '' end, ' ' order by rolname) from pg_roles where rolcanlogin")"
    echo "domains:                   $(pg -c "select count(*) from v_domains")"
    ;;
  apply)
    D=$(domain_uuid "${2:?domain name}"); [ -n "$D" ] || { echo "no domain $2: nothing changed" >&2; exit 1; }
    [ "$(pg -c "select count(*) from pg_roles where rolname = 'photonvox_rw'")" = 1 ] || { echo "photonvox_rw is not there (gate-rw.sh first): nothing changed" >&2; exit 1; }
    [ "$(pg -c "select count(*) from pg_class where relname = 'photonvox_managed_domain' or (relrowsecurity and relname in ($(list "$TEN")))")" = 0 ] \
      || { echo "already applied, or row security is on one of the tables (gate-rw-scope.sh undo first): nothing changed" >&2; exit 1; }
    ( cd / && runuser -u postgres -- psql -d fusionpbx -qX -v ON_ERROR_STOP=1 -v domain="$D" ) < gate-rw-scope.sql
    verify "$D"
    ;;
  verify) D=$(domain_uuid "${2:?domain name}"); verify "$D" ;;
  undo)
    pg -c "set client_min_messages = warning" -c "begin" -c "do \$\$ declare t text; begin
      foreach t in array array[$(list "$TEN")] loop
        execute format('drop policy if exists photonvox_rw_scope_insert on %I', t); execute format('drop policy if exists photonvox_rw_scope_update on %I', t);
        execute format('drop policy if exists photonvox_rw_delete on %I', t); execute format('drop policy if exists photonvox_rw_update on %I', t);
        execute format('drop policy if exists photonvox_rw_insert on %I', t); execute format('drop policy if exists photonvox_everyone on %I', t);
        execute format('alter table %I disable row level security', t);
      end loop; end \$\$" \
      -c "revoke insert (domain_uuid, domain_name, domain_enabled, domain_description, insert_date) on v_domains from photonvox_rw" \
      -c "revoke delete on v_domains from photonvox_rw" -c "drop table if exists photonvox_managed_domain" \
      -c "drop function if exists photonvox_ten(text, text, text)" -c "commit"
    echo "removed: row security on $(pg -c "select count(*) from pg_class where relrowsecurity and relname in ($(list "$TEN"))") of the ten tables, policies $(pg -c "select count(*) from pg_policies where policyname like 'photonvox%'"), list $(pg -c "select count(*) from pg_class where relname = 'photonvox_managed_domain'"), function $(pg -c "select count(*) from pg_proc where proname = 'photonvox_ten'")"
    ;;
  *) echo "usage: gate-rw-scope.sh check|apply|verify <domain name> | undo" >&2; exit 2 ;;
esac
