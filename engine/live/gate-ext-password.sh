#!/usr/bin/env bash
# PhotonVox's write role reads one extension's SIP password at a time, in a domain it manages (engine/live/gate-ext-password.sql). Runs ON
# CT 600, from /root/photon-changes, after gate-rw.sh and gate-rw-scope.sh. The exact commands, each needing Connor's go, are in docs/DEPLOY.md
# ("Hickory fully managed").
#   gate-ext-password.sh check  <domain name>   read-only: the role, the managed list, whether the function is there
#   gate-ext-password.sh apply  <domain name>   gate-ext-password.sql in one transaction, then verify
#   gate-ext-password.sh verify <domain name>   read-only in effect: as photonvox_rw and photonvox_ro, in transactions that are rolled back
#                                               (only counts and yes/no are printed, never a password: no check selects a value that could be one, so even a failing check prints none)
#   gate-ext-password.sh undo                   the function dropped
set -euo pipefail
cd "${PHOTON_CHANGES:-/root/photon-changes}"
pg() { ( cd / && runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 "$@" ); }
domain_uuid() { pg -c "select domain_uuid from v_domains where domain_name = '$1'"; }
WORK=$(mktemp -d); trap 'rm -rf "$WORK"' EXIT
# A test as <role>: its SQL in a transaction that is rolled back; prints the first line of what it selected, or the error's first words.
as_role() { pg -c "begin" -c "set local role $1" -c "$2" -c "rollback" 2>"$WORK/err" | head -1 | tr -d '\n' | { read -r x || true; echo "${x:-$(head -c 100 "$WORK/err" | tr '\n' ' ')}"; }; }

verify() {
  local D=$1 bad=0 other
  ok() { if [[ "$2" == $3 ]]; then echo "ok    $1"; else echo "FAIL  $1 (got $2, wanted $3)"; bad=1; fi; }
  other=$(pg -c "select domain_uuid from v_domains where domain_uuid <> '$D' and domain_uuid not in (select domain_uuid from photonvox_managed_domain) limit 1")
  ext=$(pg -c "select extension from v_extensions where domain_uuid = '$D' order by extension limit 1")
  ok "the function is there, a security definer with a fixed search_path" "$(pg -c "select prosecdef and proconfig is not null from pg_proc where proname = 'photonvox_extension_password'")" t
  ok "only photonvox_rw may run it (not PUBLIC)" "$(pg -c "select string_agg(r.rolname, ',' order by r.rolname) from pg_roles r where has_function_privilege(r.oid, 'photonvox_extension_password(uuid, text)', 'execute') and not r.rolsuper")" "photonvox_rw"
  ok "  and not photonvox_ro" "$(pg -c "select has_function_privilege('photonvox_ro', 'photonvox_extension_password(uuid, text)', 'execute')")" f
  ok "the column itself is still not readable by photonvox_rw" "$(as_role photonvox_rw "select count(password) from v_extensions")" "*permission denied*"
  ok "an extension of the managed domain: a password comes back (length only)" "$(as_role photonvox_rw "select length(photonvox_extension_password('$D', '$ext')) > 0")" t
  ok "an extension that does not exist: nothing" "$(as_role photonvox_rw "select photonvox_extension_password('$D', 'no-such-extension') is null")" t
  ok "photonvox_ro may not run it" "$(as_role photonvox_ro "select photonvox_extension_password('$D', '$ext') is not null")" "*permission denied*"
  if [ -n "$other" ]; then
    other_ext=$(pg -c "select extension from v_extensions where domain_uuid = '$other' limit 1")
    ok "a domain PhotonVox does not manage: nothing" "$(as_role photonvox_rw "select photonvox_extension_password('$other', '$other_ext') is null")" t
  else
    echo "skip  (no other domain on this engine to test against)"
  fi
  [ $bad = 0 ]
}

case "${1:-}" in
  check)
    D=$(domain_uuid "${2:?domain name}"); echo "domain $2:      ${D:-NOT FOUND}"
    echo "photonvox_rw role:     $(pg -c "select count(*) from pg_roles where rolname = 'photonvox_rw'")"
    echo "the managed list:      $(pg -c "select count(*) from pg_class where relname = 'photonvox_managed_domain'") (1 once gate-rw-scope is applied)"
    echo "the function:          $(pg -c "select count(*) from pg_proc where proname = 'photonvox_extension_password'") (0 before apply)"
    ;;
  apply)
    D=$(domain_uuid "${2:?domain name}"); [ -n "$D" ] || { echo "no domain $2: nothing changed" >&2; exit 1; }
    [ "$(pg -c "select count(*) from pg_class where relname = 'photonvox_managed_domain'")" = 1 ] || { echo "gate-rw-scope.sh is not applied: nothing changed" >&2; exit 1; }
    [ "$(pg -c "select count(*) from pg_proc where proname = 'photonvox_extension_password'")" = 0 ] || { echo "already applied (undo first): nothing changed" >&2; exit 1; }
    ( cd / && runuser -u postgres -- psql -d fusionpbx -qX -v ON_ERROR_STOP=1 ) < gate-ext-password.sql
    verify "$D"
    ;;
  verify) D=$(domain_uuid "${2:?domain name}"); verify "$D" ;;
  undo)
    pg -c "drop function if exists photonvox_extension_password(uuid, text)"
    echo "removed: function $(pg -c "select count(*) from pg_proc where proname = 'photonvox_extension_password'")"
    ;;
  *) echo "usage: gate-ext-password.sh check|apply|verify <domain name> | undo" >&2; exit 2 ;;
esac
