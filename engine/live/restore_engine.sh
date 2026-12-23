#!/usr/bin/env bash
# Restore a whole-engine backup (engine/live/backup_engine.sh) onto a FusionPBX engine built at the same versions (engine/staging/build.sh, or
# a scratch engine). Runs ON the target, as root. docs/ENGINE.md "Backup and restore".
#   restore_engine.sh <backup dir> --target <hostname> [--key <key.pem> --cert <cert.pem>] [--keep-gateways] [--start] [--calls-ok]
# IT ERASES THE DATABASE OF THE MACHINE IT RUNS ON. So (December audit, VOX-B-10), before anything is stopped or changed: --target must be this
# machine's own name; no call may be up (--calls-ok ends them); --keep-gateways is refused unless the backup is of an engine with this very name
# (two engines on one trunk is worse than none); and the database and the configuration that are here now are saved to
# /root/photon-changes/before-restore-<time>/ first. No such copy, no restore.
# In order: the parts unsealed (when sealed) into a private folder and checked against MANIFEST's sha256; FreeSWITCH stopped; the
# FusionPBX database dropped and restored whole from the dump (with its encoding; roles its grants name are made first, without a login,
# so every grant and row-level policy restores: their passwords are set again with gate-1c.sh / gate-rw.sh); **every gateway switched off**
# (v_gateways.enabled), unless --keep-gateways (a real recovery onto the engine's own address, never a drill); the files put back where they
# were (owners and modes as saved); FusionPBX's login given the password its restored config.conf names (never printed); the cache
# emptied; SIP text messages and XML DTDs put off where the backup is from before 2026-12-22 (docs/ENGINE-CHAT-OFF.md); then, with --start,
# FreeSWITCH started. Prints each step's time and the counts against MANIFEST's.
# A DRILL TARGET MUST NOT REACH A CARRIER: on LXC 800 it runs on an internal Docker network (engine/scratch/restore-drill.sh); a staging
# container has its nftables guard. Gateways are off anyway.
set -euo pipefail
USAGE="usage: restore_engine.sh <backup dir> --target <hostname> [--key <key.pem> --cert <cert.pem>] [--keep-gateways] [--start] [--calls-ok]"
SRC=${1:?$USAGE}; shift
KEY='' CERT='' KEEP=0 START=0 TARGET='' CALLS_OK=0
while [ $# -gt 0 ]; do
  case $1 in --key) KEY=$2; shift 2;; --cert) CERT=$2; shift 2;; --keep-gateways) KEEP=1; shift;; --start) START=1; shift;;
             --target) TARGET=${2:-}; shift 2 || { echo "$USAGE" >&2; exit 2; };; --calls-ok) CALLS_OK=1; shift;;
             *) echo "unknown option $1" >&2; exit 2;; esac
done
# >>> engine settings: the same block in engine/staging/build.sh, engine/scratch/install.sh and engine/live/restore_engine.sh
# FreeSWITCH has SIP text messages and XML DTDs on by default, and up to 1.11.2 each opens a hole (docs/ENGINE-CHAT-OFF.md). This adds the
# rows every SIP profile and FusionPBX's Variables need, where they are missing, and the line in vars.xml that FreeSWITCH reads at its start
# (the statements are engine/live/chat-off's). Safe to run again. A running FreeSWITCH changes only when it is started again or told to.
engine_settings() {   # engine_settings <command that runs SQL from its standard input>
  "$@" <<'SQL'
insert into v_sip_profile_settings (sip_profile_setting_uuid, sip_profile_uuid, sip_profile_setting_name, sip_profile_setting_value, sip_profile_setting_enabled, sip_profile_setting_description, insert_date)
select gen_random_uuid(), p.sip_profile_uuid, 'enable-chat', 'false', true, 'Photon: SIP text messages off (GHSA-mg63-h38w-8p9p)', now()
from v_sip_profiles p
where not exists (select 1 from v_sip_profile_settings s where s.sip_profile_uuid = p.sip_profile_uuid and s.sip_profile_setting_name = 'enable-chat');
insert into v_vars (var_uuid, var_category, var_name, var_value, var_command, var_hostname, var_enabled, var_description, insert_date)
select gen_random_uuid(), 'Security', 'xml_disable_dtd', 'true', 'set', null, true, 'Photon: ignore DTD entity and attribute declarations in XML (GHSA-f73w)', now()
where not exists (select 1 from v_vars where var_name = 'xml_disable_dtd');
SQL
  if ! grep -q 'data="xml_disable_dtd=' "${VARS_XML:=/etc/freeswitch/vars.xml}"; then
    dtd_line='<X-PRE-PROCESS cmd="set" data="xml_disable_dtd=true" />'
    if grep -q '^[[:space:]]*</include>' "$VARS_XML"; then sed -i "s|^[[:space:]]*</include>|$dtd_line\n&|" "$VARS_XML"; else echo "$dtd_line" >> "$VARS_XML"; fi
  fi
  grep -q 'data="xml_disable_dtd=true"' "$VARS_XML"
}
# <<< engine settings

pg() { ( cd / && runuser -u postgres -- psql -qtAX -v ON_ERROR_STOP=1 "$@" ); }
t() { date +%s.%N; }
since() { awk -v a="$1" -v b="$(t)" 'BEGIN { printf "%.2f", b - a }'; }
step() { echo "== $1 ($(since "$T") s)"; T=$(t); }
# 0. The right machine, a quiet one, and what is on it now kept
HERE=$(hostname); FROM=$(sed -n 's/^engine  *//p' "$SRC/MANIFEST" 2> /dev/null | head -n 1 || true); MADE=$(sed -n 's/^made  *//p' "$SRC/MANIFEST" 2> /dev/null | head -n 1 || true)
[ -n "$FROM" ] || { echo "STOP: $SRC has no MANIFEST naming its engine: not a backup of backup_engine.sh; nothing was done" >&2; exit 1; }
[ -n "$TARGET" ] || { echo "STOP: --target <hostname> is needed. This machine is $HERE; its database would be erased and the backup of $FROM put in its place" >&2; exit 2; }
[ "$TARGET" = "$HERE" ] || { echo "STOP: this is $HERE, not $TARGET; nothing was done" >&2; exit 1; }
[ $KEEP = 0 ] || [ "${FROM%%.*}" = "${HERE%%.*}" ] || { echo "STOP: --keep-gateways would let $HERE use $FROM's trunks; it is for $FROM itself, rebuilt. Nothing was done" >&2; exit 1; }
up=$(fs_cli -x 'show channels count' 2> /dev/null | tr -dc '0-9' || true)
[ "${up:-0}" = 0 ] || [ $CALLS_OK = 1 ] || { echo "STOP: $up channel(s) up on $HERE; wait, or --calls-ok ends them. Nothing was done" >&2; exit 1; }
echo "the backup of $FROM, made $MADE, goes onto $HERE"
if [ "$(pg -d postgres -c "select count(*) from pg_database where datname = 'fusionpbx'")" = 1 ]; then
  OLD=/root/photon-changes/before-restore-$(date -u +%Y%m%dT%H%M%SZ); ( umask 077; mkdir -p "$OLD" )
  ( umask 077; cd / && runuser -u postgres -- pg_dump -Fc fusionpbx > "$OLD/fusionpbx.dump" )
  n=$(pg_restore -l "$OLD/fusionpbx.dump" 2> /dev/null | grep -c 'TABLE DATA' || true)
  [ "$n" -gt 0 ] || { echo "STOP: the database that is here now could not be saved to $OLD; nothing was changed" >&2; exit 1; }
  ( umask 077; tar -C / --ignore-failed-read -czf "$OLD/etc.tar.gz" etc/fusionpbx etc/freeswitch 2> /dev/null ) || { echo "STOP: /etc/fusionpbx and /etc/freeswitch could not be saved to $OLD; nothing was changed" >&2; exit 1; }
  echo "saved first: what $HERE has now ($n tables, its configuration) in $OLD"
fi
WORK=$(mktemp -d /var/tmp/photonvox-restore.XXXXXX); chmod 711 "$WORK"
# A connection lost half way does not stop it (the database would be gone and FreeSWITCH down); what it says is kept in LOG. When it breaks off
# after the erasing began, it says so and where the way back is.
ERASING=0 LOG=/var/tmp/photonvox-restore-$(date -u +%Y%m%dT%H%M%SZ).log
trap 'rc=$?; rm -rf "$WORK"; if [ $rc != 0 ] && [ $ERASING = 1 ]; then echo "BROKE OFF (status $rc): FreeSWITCH is stopped and the database is erased or half restored. NO PHONE WORKS HERE, 911 included. Run the same command again, or put back what was here: ${OLD:-nothing was}" >&2; fi' EXIT
( umask 077; : > "$LOG" ); trap '' HUP PIPE; exec > >(tee -a "$LOG") 2> >(tee -a "$LOG" >&2)
T0=$(t); T=$T0

# 1. the parts, unsealed and checked
for part in fusionpbx.dump files.tar.gz; do
  sealed=$(cd "$SRC" && ls -d "$part".enc "$part".enc.[0-9][0-9][0-9] 2> /dev/null | sort || true)      # one sealed file (before 2026-12-22) or its pieces
  if [ -n "$sealed" ]; then
    [ -n "$KEY" ] && [ -n "$CERT" ] || { echo "$part is sealed: give --key and --cert" >&2; exit 1; }
    [ "$sealed" = "$(awk -v p="$part.enc" '$1 == "part" && ($2 == p || index($2, p ".") == 1) { print $2 }' "$SRC/MANIFEST" | sort)" ] \
      || { echo "$part's sealed pieces are not the ones MANIFEST names" >&2; exit 1; }
    : > "$WORK/$part"
    for f in $sealed; do
      want=$(awk -v p="$f" '$1 == "part" && $2 == p { print $4 }' "$SRC/MANIFEST")
      [ "$(sha256sum "$SRC/$f" | cut -c1-64)" = "$want" ] || { echo "$f does not match MANIFEST" >&2; exit 1; }
      openssl cms -decrypt -binary -inform DER -in "$SRC/$f" -inkey "$KEY" -recip "$CERT" >> "$WORK/$part"
    done
  else
    want=$(awk -v p="$part" '$1 == "part" && $2 == p { print $4 }' "$SRC/MANIFEST")
    [ "$(sha256sum "$SRC/$part" | cut -c1-64)" = "$want" ] || { echo "$part does not match MANIFEST" >&2; exit 1; }
    cp "$SRC/$part" "$WORK/$part"
  fi
done
chmod 644 "$WORK/fusionpbx.dump"         # postgres reads it from this private folder (711: nobody can list it)
step "unsealed and checked against MANIFEST"

# 2. FreeSWITCH stopped (systemd where there is one; a scratch engine has none)
if command -v systemctl > /dev/null && systemctl is-active --quiet freeswitch 2>/dev/null; then systemctl stop freeswitch
else fs_cli -x "fsctl shutdown" > /dev/null 2>&1 || true; for i in $(seq 1 20); do pgrep -x freeswitch > /dev/null || break; sleep 1; done; fi
step "FreeSWITCH stopped"

# 3. the database, whole
for role in $(runuser -u postgres -- pg_restore -f - --schema-only "$WORK/fusionpbx.dump" | grep -oE '(TO|FROM) [a-z_][a-z0-9_]*' | awk '{print $2}' | sort -u); do
  case $role in public|postgres|fusionpbx) ;; *) pg -d postgres -c "do \$\$ begin if not exists (select 1 from pg_roles where rolname = '$role') then
                                                 create role $role nologin; raise notice 'made role % (no login)', '$role'; end if; end \$\$" ;; esac
done
pg -d postgres -c "select pg_terminate_backend(pid) from pg_stat_activity where datname = 'fusionpbx' and pid <> pg_backend_pid()" > /dev/null
ERASING=1
pg -d postgres -c "drop database if exists fusionpbx"
( cd / && runuser -u postgres -- pg_restore -C -d postgres "$WORK/fusionpbx.dump" ) 2> "$WORK/pg_restore.err" || true
errors=$(grep -c '^pg_restore: error' "$WORK/pg_restore.err" || true)
[ "$(pg -d fusionpbx -c 'select count(*) from v_domains')" -gt 0 ] || { cat "$WORK/pg_restore.err" >&2; echo "the database did not restore" >&2; exit 1; }
step "database restored ($errors pg_restore errors$([ "$errors" = 0 ] || echo ": $(grep '^pg_restore: error' "$WORK/pg_restore.err" | head -3 | tr '\n' ' ')"))"

# 4. every gateway off (a drill must never reach a carrier)
if [ $KEEP = 0 ]; then
  echo "   gateways switched off: $(pg -d fusionpbx -c "with x as (update v_gateways set enabled = 'false' where enabled is distinct from 'false' returning 1) select count(*) from x") (of $(pg -d fusionpbx -c 'select count(*) from v_gateways'))"
fi
step "gateways"

# 5. the files, as saved; FusionPBX's login as its config.conf says; the cache emptied
tar -C / -xzpf "$WORK/files.tar.gz"
pw=$(sed -n 's/^database\.0\.password *= *//p' /etc/fusionpbx/config.conf | head -1)
[ -n "$pw" ] && printf "alter role fusionpbx with password '%s';\n" "$pw" | ( cd / && runuser -u postgres -- psql -qX -d postgres -v ON_ERROR_STOP=1 ) > /dev/null
unset pw
find /var/cache/fusionpbx -mindepth 1 -delete
step "files restored ($(tar -tzf "$WORK/files.tar.gz" | wc -l) entries), FusionPBX's login set, cache emptied"

# 6. What every engine must have, also when the backup is from before it did
engine_settings pg -d fusionpbx
on=$(pg -d fusionpbx -c "select coalesce(string_agg(p.sip_profile_name, ', ' order by p.sip_profile_name), '') from v_sip_profiles p where p.sip_profile_enabled is true and coalesce((select string_agg(s.sip_profile_setting_value, ',') from v_sip_profile_settings s where s.sip_profile_uuid = p.sip_profile_uuid and s.sip_profile_setting_name = 'enable-chat' and s.sip_profile_setting_enabled is true), '') <> 'false'")
[ -z "$on" ] || echo "   LOOK: the backup turns SIP text messages ON for $on; turn them off before phones reach this engine (docs/ENGINE-CHAT-OFF.md)"
step "SIP text messages and XML DTDs off"

# 7. FreeSWITCH, when asked
if [ $START = 1 ]; then
  if command -v systemctl > /dev/null && systemctl list-unit-files freeswitch.service > /dev/null 2>&1 && [ -d /run/systemd/system ]; then systemctl start freeswitch
  else /usr/bin/freeswitch -u www-data -g www-data -ncwait -nonat > /var/log/freeswitch/console.log 2>&1; fi
  for i in $(seq 1 30); do fs_cli -x status > /dev/null 2>&1 && break; sleep 1; done
  sleep 3
  step "FreeSWITCH started: $(fs_cli -x 'sofia status' | awk '$2 == "profile" && /RUNNING/' | wc -l) SIP profiles running, $(fs_cli -x 'sofia status gateway' | awk '$1 ~ /::/ && $1 != "Profile::Gateway-Name"' | wc -l) gateways"
  echo "   XML DTDs off in FreeSWITCH: $(fs_cli -x 'global_getvar xml_disable_dtd' | tr -d '[:space:]' || true) (true expected)"
fi

pgc() { pg -d fusionpbx -c "$1"; }
echo "== counts (restored / in MANIFEST)"
for k in "domains:select count(*) from v_domains" "extensions:select count(*) from v_extensions" "voicemail boxes:select count(*) from v_voicemails" \
         "voicemail msgs:select count(*) from v_voicemail_messages" "gateways:select count(*) from v_gateways" "dial plans:select count(*) from v_dialplans" \
         "call records:select count(*) from v_xml_cdr"; do
  printf '   %-17s %s / %s\n' "${k%%:*}" "$(pgc "${k#*:}")" "$(awk -v k="${k%%:*}" 'substr($0, 1, length(k)) == k { print $NF }' "$SRC/MANIFEST")"
done
printf '   %-17s %s / %s\n' "storage files" "$(find /var/lib/freeswitch/storage -type f | wc -l)" "$(sed -n 's/^storage files *\([0-9]*\).*/\1/p' "$SRC/MANIFEST")"
printf '   %-17s %s / %s\n' "recordings files" "$(find /var/lib/freeswitch/recordings -type f | wc -l)" "$(sed -n 's/^recordings files *\([0-9]*\).*/\1/p' "$SRC/MANIFEST")"
echo "== restored in $(since "$T0") s"
if [ $KEEP = 0 ]; then
  echo
  echo "ALL GATEWAYS ARE OFF: no call goes out of this engine and none comes in, and 911 DOES NOT WORK on it."
  echo "  A drill: leave them off. This engine is to serve phones: turn on its own trunks (v_gateways.enabled, or FusionPBX > Accounts > Gateways)," \
    "clear /var/cache/fusionpbx, 'sofia profile <name> rescan', then a call out and a call in before any phone is pointed at it."
fi
