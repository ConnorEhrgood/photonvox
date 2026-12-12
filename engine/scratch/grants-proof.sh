#!/usr/bin/env bash
# The live engine's PhotonVox roles on a scratch engine, then gate-rw-scope.sh's check, apply (with its verify), verify, undo, and apply
# again (left applied for the add-domain proof). Proves engine/live/gate-rw-scope.sql on FusionPBX 5.5.12's own schema; nothing of
# production is used. The roles' passwords are made in the engine (/root/photon-changes/*.pass, mode 600) and never printed.
#   engine/scratch/grants-proof.sh <engine name> <the managed domain's name>
set -euo pipefail
cd "$(dirname "$0")/../.."
NAME=${1:?engine}; DOM=${2:?domain name}
S=engine/scratch/scratch.sh
$S x "$NAME" mkdir -p -m 700 /root/photon-changes
for f in gate-1c.sql gate-rw.sql gate-rw-scope.sql gate-rw-scope.sh; do $S x "$NAME" tee /root/photon-changes/$f < engine/live/$f > /dev/null; done
# The two roles as gate-1c.sh and gate-rw.sh make them (their pg_hba lines are the scratch engine's own: photonvox_* by password).
if [ "$($S sql "$NAME" "select count(*) from pg_roles where rolname in ('photonvox_ro', 'photonvox_rw')")" = 0 ]; then
  $S x "$NAME" bash /dev/stdin <<'IN'
set -euo pipefail
cd /root/photon-changes
umask 077
for r in ro rw; do openssl rand -hex 24 > photonvox_$r.pass 2>/dev/null || head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n' > photonvox_$r.pass; done
{ printf "\\set pw '%s'\n" "$(cat photonvox_ro.pass)"; cat gate-1c.sql; } | runuser -u postgres -- psql -d fusionpbx -qX -v ON_ERROR_STOP=1
{ printf "\\set pw '%s'\n" "$(cat photonvox_rw.pass)"; cat gate-rw.sql; } | runuser -u postgres -- psql -d fusionpbx -qX -v ON_ERROR_STOP=1
echo "roles made: photonvox_ro (password $(wc -c < photonvox_ro.pass) chars), photonvox_rw (password $(wc -c < photonvox_rw.pass) chars)"
IN
fi
run() { echo "== gate-rw-scope.sh $*"; $S x "$NAME" bash /root/photon-changes/gate-rw-scope.sh "$@"; }
run check "$DOM"
run apply "$DOM"
run verify "$DOM"
echo "== FusionPBX's own login still writes every domain (a superuser): an update in a rolled-back transaction"
$S x "$NAME" runuser -u postgres -- psql -d fusionpbx -qtAX -c "begin" -c "set local role fusionpbx" \
  -c "with x as (update v_extensions set description = description returning 1) select count(*) || ' rows' from x" -c "rollback"
run undo
echo "== after undo: policies $($S sql "$NAME" "select count(*) from pg_policies where policyname like 'photonvox%'"), row security on $($S sql "$NAME" "select count(*) from pg_class where relrowsecurity"), v_domains grants to photonvox_rw $($S sql "$NAME" "select count(*) from information_schema.column_privileges where grantee = 'photonvox_rw' and table_name = 'v_domains' and privilege_type <> 'SELECT'")+$($S sql "$NAME" "select count(*) from information_schema.role_table_grants where grantee = 'photonvox_rw' and table_name = 'v_domains' and privilege_type <> 'SELECT'")"
run apply "$DOM" > /dev/null && echo "== applied again (for the add-domain proof)"
