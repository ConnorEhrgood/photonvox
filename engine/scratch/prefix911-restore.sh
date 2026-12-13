#!/usr/bin/env bash
# Runs INSIDE a scratch engine (scratch.sh x <name> bash /dev/stdin <dump> < this file): a pg_dump -Fc of FusionPBX's database restored
# whole into the engine, then made safe for a closed proof: every gateway switched off and its credentials replaced, every extension's SIP
# password replaced by a random one (kept in $PWDIR/pw, mode 600, in a folder of mode 700), FreeSWITCH started again. Nothing
# customer-specific leaves the container. engine/scratch/prefix911.py runs it.
set -euo pipefail
DUMP=${1:?dump}
PWDIR=${2:-/root/p911}          # where the SIP passwords are kept (root only): the proof that calls it names its own
pg() { ( cd / && runuser -u postgres -- psql -qtAX -v ON_ERROR_STOP=1 "$@" ); }
for i in $(seq 1 90); do fs_cli -x status > /dev/null 2>&1 && break; sleep 1; done      # a fresh engine's FreeSWITCH may still be starting
fs_cli -x "fsctl shutdown" > /dev/null 2>&1 || true
for i in $(seq 1 60); do pgrep -x freeswitch > /dev/null || break; sleep 1; done
pgrep -x freeswitch > /dev/null && { pkill -9 -x freeswitch; sleep 2; } || true
for role in $(runuser -u postgres -- pg_restore -f - --schema-only "$DUMP" | grep -oE '(TO|FROM) [a-z_][a-z0-9_]*' | awk '{print $2}' | sort -u); do
  case $role in public|postgres|fusionpbx) ;; *) pg -d postgres -c "do \$\$ begin if not exists (select 1 from pg_roles where rolname = '$role') then create role $role nologin; end if; end \$\$" ;; esac
done
pg -d postgres -c "select pg_terminate_backend(pid) from pg_stat_activity where datname = 'fusionpbx' and pid <> pg_backend_pid()" > /dev/null
pg -d postgres -c "drop database if exists fusionpbx" -c "create database fusionpbx owner fusionpbx"
( cd / && runuser -u postgres -- pg_restore -d fusionpbx "$DUMP" ) 2> /tmp/pg_restore.err || true
echo "restored; pg_restore errors: $(grep -c '^pg_restore: error' /tmp/pg_restore.err || true)"
grep '^pg_restore: error' /tmp/pg_restore.err | head -3 || true
# Safe for a closed proof (the network has no way out anyway): no carrier credentials, no gateway loaded.
pg -d fusionpbx -c "update v_gateways set enabled = 'false', username = 'scratch', password = 'scratch', proxy = '192.0.2.1', register = 'false'"
install -d -m 700 "$PWDIR"
umask 077
: > "$PWDIR/pw"
for ext in $(pg -d fusionpbx -c "select extension_uuid from v_extensions"); do
  p=$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')
  pg -d fusionpbx -c "update v_extensions set password = '$p' where extension_uuid = '$ext'"
  echo "$(pg -d fusionpbx -c "select extension from v_extensions where extension_uuid = '$ext'") $p" >> "$PWDIR/pw"
done
find /var/cache/fusionpbx -type f -delete 2>/dev/null || true
chown -R www-data:www-data /var/lib/freeswitch /var/log/freeswitch /etc/freeswitch /usr/share/freeswitch /var/run/freeswitch 2>/dev/null || true
/usr/bin/freeswitch -u www-data -g www-data -ncwait -nonat > /var/log/freeswitch/console.log 2>&1
for i in $(seq 1 30); do fs_cli -x status > /dev/null 2>&1 && break; sleep 1; done
# FreeSWITCH finds its own address from the default route, and an internal network has none: it would bind to 127.0.0.1 and no phone
# could reach it. Told the container's address, the profiles are started again from a fresh read of their settings.
ME=$(hostname -i | awk '{print $1}')
fs_cli -x "global_setvar local_ip_v4=$ME" > /dev/null
for try in 1 2 3; do       # the settings are read through a cache FusionPBX writes at each restart: until it holds the new address, again
  find /var/cache/fusionpbx -maxdepth 1 -name '*configuration*' -type f -delete
  fs_cli -x "sofia profile internal restart" > /dev/null; sleep 4
  fs_cli -x "sofia profile external restart" > /dev/null; sleep 3
  fs_cli -x 'sofia status' | grep -q "mod_sofia@$ME:5060" && break
done
echo "profiles: $(fs_cli -x 'sofia status' | awk '$2 == "profile" {print $1 "=" $3}' | tr '\n' ' ')"
echo "gateways loaded in FreeSWITCH: $(fs_cli -x 'sofia status gateway' | awk '$1 ~ /::/ && $1 != "Profile::Gateway-Name"' | wc -l)"
echo "extensions with a new password: $(wc -l < "$PWDIR/pw")"
