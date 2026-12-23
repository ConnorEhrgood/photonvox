#!/usr/bin/env bash
# No fax number on an engine until FusionPBX is updated (December audit 2026-12-22, DEP-6): in FusionPBX 5.5.12 an incoming fax call can run
# commands on the engine through the caller's name (CVE-2026-151154, 9.8; fixed in 5.7.2). It needs a fax server (a v_fax row), and no engine has
# one. Whoever adds the first one, in FusionPBX's own page, opens the engine to every caller in the world without being told. This makes the
# database refuse it, with the reason. Runs ON the engine, as root; NEVER run on a real engine yet, on CT 600 only with Connor's go:
#   no-fax.sh check     read only: fax servers there now, whether the refusal is in place, FusionPBX's version
#   no-fax.sh apply     the refusal: a trigger on v_fax, for everybody, FusionPBX's own login included. Stops when a fax server is there already
#   no-fax.sh undo      takes it away: only once this engine's FusionPBX is 5.7.2 or later (docs/ENGINE-UPGRADE.md), unless --anyway
# No restart, no change to a call or a phone. PhotonVox itself has no fax feature, and its login cannot write that table.
set -euo pipefail
CMD=${1:-}; [[ "$CMD" =~ ^(check|apply|undo)$ ]] || { echo "usage: no-fax.sh check | apply | undo [--anyway]" >&2; exit 2; }
SOFT=${FUSIONPBX:-/var/www/fusionpbx}/core/software/resources/classes/software.php
pg() { ( cd / && runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 "$@" ); }
servers() { pg -c "select count(*) from v_fax"; }
there() { pg -c "select count(*) from pg_trigger where tgname = 'photonvox_no_fax' and tgrelid = 'v_fax'::regclass and tgenabled <> 'D'"; }
version() { sed -n "s/.*return '\([0-9.]*\)'.*/\1/p" "$SOFT" 2> /dev/null | head -n 1; }
V=$(version || true)
fixed() { [[ "$V" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] && [ "$(printf '%s\n5.7.2\n' "$V" | sort -V | head -n 1)" = 5.7.2 ]; }
say() {
  local n; n=$(servers)
  [ "$n" = 0 ] && echo "ok    no fax server on this engine" || echo "FAIL  $n fax server(s) on this engine: $(fixed && echo "FusionPBX $V has the fix" || echo "an incoming fax call can run commands (CVE-2026-151154); switch them off today")"
  if [ "$(there)" = 1 ]; then echo "ok    a new one is refused"
  elif fixed; then echo "ok    a new one is allowed: FusionPBX $V has the fix"
  else echo "FAIL  a new one is NOT refused (FusionPBX ${V:-of an unknown version})"; fi
}
case "$CMD" in
  check) out=$(say); echo "$out"; ! grep -q '^FAIL' <<<"$out" ;;
  apply)
    [ "$(servers)" = 0 ] || { say >&2; echo "nothing was changed" >&2; exit 1; }
    pg > /dev/null <<'SQL'
begin;
create or replace function photonvox_no_fax() returns trigger language plpgsql as $f$
begin
  raise exception 'No fax server on this engine: an incoming fax could run commands on it (CVE-2026-151154). Photon adds fax once FusionPBX is 5.7.2 or later.';
end $f$;
drop trigger if exists photonvox_no_fax on v_fax;
create trigger photonvox_no_fax before insert on v_fax for each row execute function photonvox_no_fax();
commit;
SQL
    say ;;
  undo)
    fixed || [ "${2:-}" = --anyway ] || { echo "STOP: FusionPBX is ${V:-of an unknown version} here, and the fix is in 5.7.2: the refusal stays (--anyway takes it away all the same)" >&2; exit 1; }
    pg -c "drop trigger if exists photonvox_no_fax on v_fax" -c "drop function if exists photonvox_no_fax()" > /dev/null
    echo "removed"; say ;;
esac
