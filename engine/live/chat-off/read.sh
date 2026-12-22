#!/bin/bash
# Read-only: what this engine has now. Prints no secrets.
Q() { (cd / && runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 -c "$1"); }
echo "host: $(hostname) $(hostname -I)"
echo "version: $(fs_cli -x version | head -1)"
echo "calls: $(fs_cli -x 'show channels count' | tr -d '\n')"
echo "registrations: $(fs_cli -x 'show registrations count' | tr -d '\n')"
echo "library knows xml_disable_dtd: $(strings /usr/lib/libfreeswitch.so.1 | grep -cx xml_disable_dtd)"
echo "profiles and gateways:"; fs_cli -x 'sofia status' | awk -F'\t' '/\t(profile|gateway)\t/{gsub(/ +/,"",$1); print "  "$1" "$2" "$NF}'
echo "profile rows in the database:"; Q "select '  '||sip_profile_name||' enabled='||sip_profile_enabled||' host='||coalesce(sip_profile_hostname,'') from v_sip_profiles order by 1"
echo "chat, message and presence settings:"; Q "select '  '||p.sip_profile_name||' '||s.sip_profile_setting_name||'='||coalesce(s.sip_profile_setting_value,'')||' enabled='||s.sip_profile_setting_enabled from v_sip_profiles p join v_sip_profile_settings s using (sip_profile_uuid) where s.sip_profile_setting_name ~ '(chat|message|manage-presence)' order by 1"
echo "Security variables in the database:"; Q "select '  '||var_name||'='||var_value||' enabled='||var_enabled from v_vars where var_category='Security' or var_name='xml_disable_dtd' order by 1"
echo "xml_disable_dtd in vars.xml: $(grep -c 'xml_disable_dtd' /etc/freeswitch/vars.xml) line(s); in the engine: $(fs_cli -x 'global_getvar xml_disable_dtd' | tr -d '\n')"
echo "cache file: $(ls /var/cache/fusionpbx/$(fs_cli -x hostname).configuration.sofia.conf 2>&1)"
