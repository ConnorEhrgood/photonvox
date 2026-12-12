#!/usr/bin/env bash
# Spike 2a's WebRTC edits on staging, scripted (docs/A1-PLAN.md §12.2; SPIKES §2a). Run by the lead from the runner over the staging key.
#   engine/staging/webrtc.sh check          read only: mod_opus (loaded, its v_modules row, modules.conf.xml), global_codec_prefs, and what
#                                           spike 2a left: internal's wss-binding and apply-candidate-acl, extensions 9001–9010 of
#                                           spike.vox.test, its backups, the list of changes waiting for a restart window
#   engine/staging/webrtc.sh apply          mod_opus loaded and persisted: its v_modules row enabled and modules.conf.xml loading it (that file
#                                           backed up as modules.conf.xml.bak-a1-<ts> first), then `load mod_opus` if FreeSWITCH lacks it.
#                                           A second run changes nothing. global_codec_prefs stays as it is: the apps profile lists its own.
#   engine/staging/webrtc.sh restore-spike  after L2: internal's apply-candidate-acl rfc1918.auto removed and `sofia profile internal rescan`
#                                           (no restart); extensions 9001–9010 removed from spike.vox.test with what FusionPBX's own
#                                           extension delete removes with them (extension users and settings, follow me and its
#                                           destinations, ring group destinations to those numbers, the voicemail boxes 9001–9010 with
#                                           their options, messages, destinations and greetings). Call records (v_xml_cdr*) and call blocks
#                                           stay, as FusionPBX leaves them, and so do the boxes' files on disk. The domain itself stays: it
#                                           is the write-path spike's reference (docs/ENGINE.md). internal's wss-binding (:7443) switched off
#                                           in the database, as FusionPBX ships it, and listed in /root/photonvox-a1/next-restart.txt: port
#                                           7443 closes at the next FreeSWITCH restart window, never by a profile restart (SPIKES §2a).
# Every row apply or restore-spike changes or deletes is saved first in /root/photonvox-a1/webrtc-<command>.bak-a1-<ts>.json on the
# engine, apart from SIP passwords, voicemail PINs and extension settings whose names look secret (their values are left out).
set -euo pipefail
cd "$(dirname "$0")/../.."
STAGING="${STAGING:-root@10.10.0.60}"
KEY="${KEY:-$HOME/.ssh/vox_staging}"
CMD=${1:-}
[ $# = 1 ] && [[ "$CMD" =~ ^(check|apply|restore-spike)$ ]] || { echo "usage: webrtc.sh check|apply|restore-spike" >&2; exit 2; }
on() { ssh -i "$KEY" -o ConnectTimeout=10 "$STAGING" "$1"; }
TS=$(date -u +%Y%m%dT%H%M%SZ)

# Everything runs on the engine as one script per command; the timestamp and the command are its arguments.
on "bash -s -- $CMD $TS" <<'REMOTE'
set -euo pipefail
CMD=$1 TS=$2
B=/root/photonvox-a1
MODS=/etc/freeswitch/autoload_configs/modules.conf.xml
q() { ( cd / && sudo -u postgres psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 "$@" ); }
H=$(fs_cli -x hostname | tr -d '\r' | head -n 1)
[[ "$H" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*$ ]] || { echo "STOP: FreeSWITCH's hostname is not a plain host name" >&2; exit 1; }
CACHE=/var/cache/fusionpbx/$H.configuration.sofia.conf
INTERNAL="select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'internal' and (sip_profile_hostname = '$H' or coalesce(sip_profile_hostname, '') = '')"
SPIKE_DOMAIN="(select domain_uuid from v_domains where domain_name = 'spike.vox.test')"
SPIKE_NUM="'^(900[1-9]|9010)\$'"
SPIKE_EXT="domain_uuid = $SPIKE_DOMAIN and extension ~ $SPIKE_NUM"
SPIKE_VM="domain_uuid = $SPIKE_DOMAIN and voicemail_id ~ $SPIKE_NUM"
loaded() { fs_cli -x 'module_exists mod_opus' | tr -d '\r\n'; }
in_file() { grep -Eq '^[[:space:]]*<load module="mod_opus"[[:space:]]*/>' "$MODS"; }
save() { umask 077; mkdir -p $B; cat > "$B/webrtc-$CMD.bak-a1-$TS.json"; echo "backup: $B/webrtc-$CMD.bak-a1-$TS.json"; }

case $CMD in
  check)
    echo "mod_opus: loaded $(loaded); v_modules enabled: $(q -c "select coalesce(string_agg(module_enabled::text, ','), 'no row') from v_modules where module_name = 'mod_opus'")"
    [ -f "$MODS" ] && { in_file && echo "mod_opus: modules.conf.xml loads it" || echo "mod_opus: modules.conf.xml does not load it"; } || echo "no $MODS"
    echo "global_codec_prefs: $(fs_cli -x 'global_getvar global_codec_prefs' | tr -d '\r')"
    echo "internal, from spike 2a (enabled settings):"
    q -c "select '  ' || sip_profile_setting_name || ' = ' || sip_profile_setting_value || case when sip_profile_setting_enabled then '' else ' (off)' end from v_sip_profile_settings where sip_profile_uuid in ($INTERNAL) and sip_profile_setting_name in ('wss-binding', 'apply-candidate-acl') order by 1"
    echo "spike.vox.test extensions 9001-9010: $(q -c "select count(*) from v_extensions where $SPIKE_EXT") rows, $(fs_cli -x 'show registrations' | grep -c 'spike\.vox\.test' || true) registrations on the engine"
    echo "spike 2a's backups: $(ls /etc/freeswitch/*.bak-webrtc-* /etc/freeswitch/autoload_configs/*.bak-webrtc-* 2>/dev/null | tr '\n' ' ' || true)"
    [ ! -s $B/next-restart.txt ] || { echo "waiting for the next FreeSWITCH restart window:"; sed 's/^/  /' $B/next-restart.txt; }
    ;;
  apply)
    row=$(q -c "select count(*) || ':' || count(*) filter (where module_enabled is true) from v_modules where module_name = 'mod_opus'")
    case $row in
      0:0)
        q -c "insert into v_modules (module_uuid, module_label, module_name, module_category, module_order, module_enabled, module_default_enabled, module_description, insert_date)
              select gen_random_uuid(), 'Opus', 'mod_opus', 'Codecs', coalesce((select max(module_order) from v_modules where module_category = 'Codecs'), 0), true, false,
                     'OPUS ultra-low delay audio codec', now()" > /dev/null
        echo "v_modules: mod_opus row added, enabled" ;;
      *:0)
        q -c "select json_agg(m) from v_modules m where module_name = 'mod_opus'" | save
        q -c "update v_modules set module_enabled = true, update_date = now() where module_name = 'mod_opus'" > /dev/null
        echo "v_modules: mod_opus enabled" ;;
      *) echo "v_modules: mod_opus already enabled" ;;
    esac
    [ -f "$MODS" ] || { echo "STOP: no $MODS" >&2; exit 1; }
    if in_file; then
      echo "modules.conf.xml: already loads mod_opus"
    else
      grep -q '</modules>' "$MODS" || { echo "STOP: $MODS has no </modules>: nothing written there" >&2; exit 1; }
      cp -p "$MODS" "$MODS.bak-a1-$TS"
      awk '/<\/modules>/ && !done { print "\t\t<load module=\"mod_opus\"/>"; done = 1 } { print }' "$MODS" > "$MODS.new"
      cat "$MODS.new" > "$MODS"; rm -f "$MODS.new"
      in_file || { cp -p "$MODS.bak-a1-$TS" "$MODS"; echo "STOP: the load line did not land; $MODS put back" >&2; exit 1; }
      echo "modules.conf.xml: loads mod_opus now (backup $MODS.bak-a1-$TS)"
    fi
    if [ "$(loaded)" = true ]; then echo "FreeSWITCH: mod_opus already loaded"
    else fs_cli -x 'load mod_opus' > /dev/null; [ "$(loaded)" = true ] || { echo "FAIL  mod_opus did not load" >&2; exit 1; }; echo "FreeSWITCH: mod_opus loaded"; fi
    fs_cli -x 'show codec' | grep -iE '^codec,opus( \(|,)' > /dev/null && echo "ok    FreeSWITCH lists the OPUS codec" || { echo "FAIL  FreeSWITCH does not list OPUS" >&2; exit 1; }
    ;;
  restore-spike)
    # Every row the steps below change or delete, in one read (the tables are FusionPBX 5.5's; a missing one stops the script here,
    # before anything changes).
    EXT="select extension_uuid from v_extensions where $SPIKE_EXT"
    FM="select follow_me_uuid from v_extensions where $SPIKE_EXT and follow_me_uuid is not null"
    VM="select voicemail_uuid from v_voicemails where $SPIKE_VM"
    rows() { echo "'$1', (select coalesce(json_agg($2), '[]') from $3 x where $4)"; }
    q -c "select json_build_object(
      $(rows candidate_acl x v_sip_profile_settings "sip_profile_uuid in ($INTERNAL) and sip_profile_setting_name in ('apply-candidate-acl', 'wss-binding')"),
      $(rows extensions "to_jsonb(x) - 'password'" v_extensions "$SPIKE_EXT"),
      $(rows extension_users x v_extension_users "extension_uuid in ($EXT)"),
      $(rows extension_settings "case when x.extension_setting_name ~* '(pass|secret|key|pin)' then to_jsonb(x) - 'extension_setting_value' else to_jsonb(x) end" v_extension_settings "extension_uuid in ($EXT)"),
      $(rows follow_me x v_follow_me "follow_me_uuid in ($FM)"),
      $(rows follow_me_destinations x v_follow_me_destinations "follow_me_uuid in ($FM)"),
      $(rows ring_group_destinations x v_ring_group_destinations "domain_uuid = $SPIKE_DOMAIN and destination_number ~ $SPIKE_NUM"),
      $(rows voicemails "to_jsonb(x) - 'voicemail_password'" v_voicemails "$SPIKE_VM"),
      $(rows voicemail_options x v_voicemail_options "voicemail_uuid in ($VM)"),
      $(rows voicemail_messages x v_voicemail_messages "voicemail_uuid in ($VM)"),
      $(rows voicemail_destinations x v_voicemail_destinations "voicemail_uuid in ($VM) or voicemail_uuid_copy in ($VM)"),
      $(rows voicemail_greetings x v_voicemail_greetings "$SPIKE_VM"))" | save
    # 1. The candidate ACL spike 2a added to internal, taken back without a restart (SPIKES §2a). A rescan only appends the candidate
    #    lists it reads (sofia.c: only the value "none" empties them), so the row is first set to none and rescanned, which empties the
    #    running profile's list (FreeSWITCH's default, wan.auto, applies again), then deleted, which is FusionPBX's stock: no row.
    n=$(q -c "with u as (update v_sip_profile_settings set sip_profile_setting_value = 'none', update_date = now() where sip_profile_uuid in ($INTERNAL) and sip_profile_setting_name = 'apply-candidate-acl' and sip_profile_setting_value = 'rfc1918.auto' returning 1) select count(*) from u")
    if [ "$n" != 0 ]; then
      rm -f "$CACHE"
      fs_cli -x 'sofia profile internal rescan' > /dev/null
      q -c "delete from v_sip_profile_settings where sip_profile_uuid in ($INTERNAL) and sip_profile_setting_name = 'apply-candidate-acl' and sip_profile_setting_value = 'none'" > /dev/null
      rm -f "$CACHE"
      echo "internal: apply-candidate-acl rfc1918.auto taken back ($n row: set to none and rescanned, so the running profile drops it, then deleted)"
    else echo "internal: no apply-candidate-acl rfc1918.auto row"; fi
    # 2. The spike's browser extensions, with what FusionPBX's own extension delete removes (app/extensions/resources/classes/extension.php
    #    delete(), and voicemail.php voicemail_delete() for the boxes), all in one transaction. Call records and call blocks keep their
    #    rows, as FusionPBX leaves them; the boxes' files on disk are left alone. The domain stays.
    q <<SQL
begin;
create temp table a1_ext on commit drop as select extension_uuid, follow_me_uuid from v_extensions where $SPIKE_EXT;
create temp table a1_vm on commit drop as select voicemail_uuid from v_voicemails where $SPIKE_VM;
delete from v_extension_users where extension_uuid in (select extension_uuid from a1_ext);
delete from v_extension_settings where extension_uuid in (select extension_uuid from a1_ext);
delete from v_follow_me_destinations where follow_me_uuid in (select follow_me_uuid from a1_ext where follow_me_uuid is not null);
delete from v_follow_me where follow_me_uuid in (select follow_me_uuid from a1_ext where follow_me_uuid is not null);
delete from v_ring_group_destinations where domain_uuid = $SPIKE_DOMAIN and destination_number ~ $SPIKE_NUM;
delete from v_voicemail_options where voicemail_uuid in (select voicemail_uuid from a1_vm);
delete from v_voicemail_messages where voicemail_uuid in (select voicemail_uuid from a1_vm);
delete from v_voicemail_destinations where voicemail_uuid in (select voicemail_uuid from a1_vm) or voicemail_uuid_copy in (select voicemail_uuid from a1_vm);
delete from v_voicemail_greetings where $SPIKE_VM;
delete from v_voicemails where voicemail_uuid in (select voicemail_uuid from a1_vm);
delete from v_extensions where extension_uuid in (select extension_uuid from a1_ext);
commit;
SQL
    for e in 9001 9002 9003 9004 9005 9006 9007 9008 9009 9010; do rm -f "/var/cache/fusionpbx/directory.$e@spike.vox.test"; done
    echo "spike.vox.test: extensions 9001-9010 removed (left: $(q -c "select count(*) from v_extensions where $SPIKE_EXT")); the domain stays"
    # 3. internal's WSS: off in the database (so the next FreeSWITCH restart closes 7443), the cache cleared, and NO rescan or profile restart.
    n=$(q -c "with u as (update v_sip_profile_settings set sip_profile_setting_enabled = false, update_date = now() where sip_profile_uuid in ($INTERNAL) and sip_profile_setting_name = 'wss-binding' and sip_profile_setting_enabled is true returning 1) select count(*) from u")
    rm -f "$CACHE"
    line="internal wss-binding (spike 2a, :7443): off in the database since $TS; port 7443 closes at the next FreeSWITCH restart"
    if [ "$n" != 0 ]; then
      umask 077; mkdir -p $B; grep -qF "internal wss-binding (spike 2a" $B/next-restart.txt 2>/dev/null || echo "$line" >> $B/next-restart.txt
      echo "internal: wss-binding switched off in the database; still listening until the next FreeSWITCH restart (listed in $B/next-restart.txt)"
    else echo "internal: wss-binding already off in the database"; fi
    ;;
esac
REMOTE
