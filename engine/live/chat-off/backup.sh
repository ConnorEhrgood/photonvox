#!/bin/bash
# Backup of everything the change touches, then a fresh render compared with the cached one (finds database changes nobody loaded yet). Changes no setting.
set -eu; umask 077; K=$(cd "$(dirname "$0")" && pwd); B=/root/photon-changes/chat-off-$(date -u +%Y%m%dT%H%M%SZ); mkdir "$B"
(cd / && runuser -u postgres -- pg_dump -d fusionpbx -Fc -t v_sip_profiles -t v_sip_profile_settings -t v_sip_profile_domains -t v_vars) > "$B/tables.dump"
cp -a /etc/freeswitch/vars.xml "$B/vars.xml"
cp -a "/var/cache/fusionpbx/$(fs_cli -x hostname).configuration.sofia.conf" "$B/sofia.conf.cache" 2>/dev/null || echo "no cached sofia.conf (fine)"
bash "$K/read.sh" > "$B/state-before.txt"
fs_cli -x 'xml_locate configuration configuration name sofia.conf' > "$B/render-before.xml"
bash "$K/render.sh" "$B" fresh
echo "tables in the dump: $(pg_restore -l "$B/tables.dump" | grep -c 'TABLE DATA')"; ls -l "$B"; echo "B=$B"
