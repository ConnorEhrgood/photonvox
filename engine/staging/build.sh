#!/bin/sh
# Build the PhotonVox staging engine (docs/ENGINE.md). Run as root on the staging container, once, on a fresh Debian 12 (about 12 minutes):
#   scp engine/staging/build.sh staging:/root/ && ssh staging 'setsid sh /root/build.sh > /root/vox-build.log 2>&1 < /dev/null &'
#
# It is the FusionPBX install script as it stood when production was installed, with every version pinned to production's
# (ARCHITECTURE §17a) and the changes docs/ENGINE.md lists. It ends with SIP text messages and XML DTDs off (docs/ENGINE-CHAT-OFF.md) and the two
# checks of app calls on (docs/ENGINE-UPGRADE.md, 1c), and says FAIL when one is not so. It configures no gateway: staging never reaches a carrier (Connor, 2026-11-13).
# The install prints the web admin's password; it goes to /root/vox-staging-admin.txt (mode 600), never into the log.
set -eu

INSTALL_REV=1d4100b95f90dfbb2206f681b0774a1925cf906f    # fusionpbx-install.sh, 2026-05-18: the script in use from then until 2026-07-30
FUSIONPBX_REV=0d7a9866f98cf63b9e1d6f5e8db52fc72f1b6049  # branch 5.5, 2026-07-30: the last commit at version 5.5.12
FREESWITCH_TAG=v1.11.5                                  # 2026-12-08: the engines' version since the upgrade (docs/ENGINE.md, "Upgrading FreeSWITCH")
FREESWITCH_COMMIT=4bd5e8085484b876ef69813d75bc73bbebf660cb
SOFIA_VERSION=1.13.20                                   # 1.11.5 refuses an older one
SOFIA_COMMIT=32d723dd1877f00ac8fa119b2544a97c460593e2
SPANDSP_TAG=v3.1.2                                      # 1.11.2 and later need 3.1.1 or newer (libspandsp.so.4)
SPANDSP_COMMIT=8a1ca58291c9d8bd2f5adf1f86f1e2d56f7b3b0d
PIN_DATE=2026-07-31                                     # libks and the optional FusionPBX apps: as they stood before 5.5.13

export DEBIAN_FRONTEND=noninteractive
log() { echo "== $(date -u +%H:%M:%S) $*"; }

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

# Only on a fresh container: the install script is not safe to run twice.
[ ! -e /var/www/fusionpbx ] && [ ! -e /etc/freeswitch ] || { echo "not a fresh container (FusionPBX or FreeSWITCH already present)"; exit 1; }
guard_before=$(nft -s list table inet vox_guard)

# Never install recommended packages (Connor's rule for the engines), for the script's own installs and for everything they pull in.
echo 'APT::Install-Recommends "0";' > /etc/apt/apt.conf.d/99-no-recommends

log "fetching the install script at $INSTALL_REV"
apt-get update
# The last three: FreeSWITCH no longer carries its own copies of these (1.11.4, 1.11.5), and the pinned install script does not know it yet.
apt-get install -y --no-install-recommends git ca-certificates libminiupnpc-dev libnatpmp-dev libsrtp2-dev
cd /usr/src
[ -d fusionpbx-install.sh ] || git clone -q https://github.com/fusionpbx/fusionpbx-install.sh.git
cd fusionpbx-install.sh
git checkout -q -f "$INSTALL_REV"
r=debian/resources

log "pinning versions"
find debian -name '*.sh' -exec sed -i -E 's/\b(apt(-get)?) +(-y +)?install +(-y +)?/\1 install -y --no-install-recommends /' {} +
sed -i "s/git checkout v\$switch_version/git checkout $FREESWITCH_TAG/" $r/switch/source-release.sh
sed -i "s/^sofia_version=[0-9.]*/sofia_version=$SOFIA_VERSION/" $r/config.sh
sed -i -E "s/^(\s*)cd libks$/\1cd libks \&\& git checkout -q \$(git rev-list -1 --before=$PIN_DATE HEAD)/" $r/switch/source-release.sh
sed -i -E "s/^(\s*)cd spandsp$/\1cd spandsp \&\& git checkout -q $SPANDSP_TAG/" $r/switch/source-release.sh
# The upstream tags are not signed: the commit each one names must be the one that was reviewed.
tag_is() { [ "$(git ls-remote "https://github.com/$1.git" "refs/tags/$2" | cut -f1)" = "$3" ] || { echo "$1 $2 is not commit $3"; exit 1; }; }
tag_is signalwire/freeswitch "$FREESWITCH_TAG" $FREESWITCH_COMMIT
tag_is freeswitch/sofia-sip "v$SOFIA_VERSION" $SOFIA_COMMIT
tag_is freeswitch/spandsp "$SPANDSP_TAG" $SPANDSP_COMMIT
sed -i "s|^git clone \$branch https://github.com/fusionpbx/fusionpbx.git /var/www/fusionpbx$|& \&\& git -C /var/www/fusionpbx checkout -q $FUSIONPBX_REV|" $r/fusionpbx.sh
sed -i -E "s|^(\s*git clone https://github.com/fusionpbx/fusionpbx-app-[a-z_]+\.git ([a-z_]+))$|\1 \&\& git -C \2 checkout -q \$(git -C \2 rev-list -1 --before=$PIN_DATE HEAD)|" $r/applications.sh
# The later script's fix for unprivileged containers (upstream 6794bc1): no realtime scheduling, which an unprivileged LXC refuses.
sed -i 's/^if \[ -e \/proc\/user_beancounters \]$/if [ -e \/proc\/user_beancounters ] || systemd-detect-virt --container --quiet/' $r/switch/package-systemd.sh
sed -i 's/s\/CPUSchedulingPolicy=rr\/;CPUSchedulingPolicy=rr\/g/s\/^\\(IOSchedulingClass\\|IOSchedulingPriority\\|CPUSchedulingPolicy\\|CPUSchedulingPriority\\)=\/;\\1=\//' $r/switch/package-systemd.sh
# The sound tarballs are not needed once unpacked (the disk is 10 GB).
echo 'rm -f /usr/share/freeswitch/sounds/*.tar.gz' >> $r/switch/source-sounds.sh

grep -q "checkout $FREESWITCH_TAG" $r/switch/source-release.sh
grep -q "checkout -q $FUSIONPBX_REV" $r/fusionpbx.sh
grep -q "^sofia_version=$SOFIA_VERSION " $r/config.sh
[ "$(grep -c 'rev-list -1 --before' $r/switch/source-release.sh)" = 1 ]
[ "$(grep -c "cd spandsp && git checkout -q $SPANDSP_TAG" $r/switch/source-release.sh)" = 1 ]
grep -q 'systemd-detect-virt' $r/switch/package-systemd.sh
git diff --stat

log "running the install"
# The install prints the admin's password: it goes to a root-only file, never into this log. (Only that file is made private: a umask around
# the install would leave everything it creates unreadable to FreeSWITCH and the web server, as the first build found.)
install -m 600 /dev/null /root/vox-staging-admin.txt
sh debian/install.sh 2>&1 | awk '/^[ \t]+password:/ { print >> "/root/vox-staging-admin.txt"; print "      password: (in /root/vox-staging-admin.txt)"; fflush(); next }
                                 { print; fflush() }'

log "after the install"
# Free the build objects; the sources stay for a rebuild.
make -C /usr/src/freeswitch-1.11 clean > /dev/null
apt-get clean
# fail2ban was started in the same step that installed rsyslog, before /var/log/auth.log existed, so its sshd jail failed; the install's advice
# is a reboot, which would also clear it.
systemctl restart fail2ban

log "SIP text messages and XML DTDs off, and FreeSWITCH started again with both"
pg() { ( cd / && runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 "$@" ); }
engine_settings pg
# >>> app sound: what engine/live/app-sound.sh does on an engine that runs (docs/ENGINE-UPGRADE.md, 1c). FreeSWITCH knows both since 1.11.2 and has
# them off; without them a stranger can redirect or take over an app call's sound. TEST FIREFOX, SAFARI AND THE ANDROID APP FIRST: one call each
# way with sound, before a customer's app uses this engine. Only Chromium was tried (2026-12-23). No sound: app-sound.sh undo.
for v in ice_verify_message_integrity=true rtp_dtls_client_cert_verify_mode=fingerprint; do
  pg -c "insert into v_vars (var_uuid, var_category, var_name, var_value, var_command, var_hostname, var_enabled, var_description, insert_date)
         select gen_random_uuid(), 'Security', '${v%%=*}', '${v#*=}', 'set', null, true, 'Photon: app sound (docs/ENGINE-UPGRADE.md 1c)', now()
         where not exists (select 1 from v_vars where var_name = '${v%%=*}')"
  if ! grep -q "data=\"${v%%=*}=" "${VARS_XML:=/etc/freeswitch/vars.xml}"; then
    if grep -q '^[[:space:]]*</include>' "$VARS_XML"; then sed -i "s|^[[:space:]]*</include>|<X-PRE-PROCESS cmd=\"set\" data=\"$v\" />\n&|" "$VARS_XML"
    else echo "<X-PRE-PROCESS cmd=\"set\" data=\"$v\" />" >> "$VARS_XML"; fi
  fi
done
# <<< app sound
rm -f /var/cache/fusionpbx/*.configuration.sofia.conf
systemctl restart freeswitch      # nothing uses this engine yet; a live one is never restarted for this (docs/ENGINE-CHAT-OFF.md)
for i in $(seq 1 60); do [ "$(fs_cli -x 'global_getvar xml_disable_dtd' 2>/dev/null)" = true ] && break; sleep 1; done
# What FreeSWITCH itself reads: sofia.conf as FusionPBX renders it (counted only: it would hold a trunk's password), and the variable.
profiles=$(pg -c "select count(*) from v_sip_profiles where sip_profile_enabled is true")
chat_off=$(fs_cli -x 'xml_locate configuration configuration name sofia.conf' | grep -c 'name="enable-chat" value="false"' || true)
dtd=$(fs_cli -x 'global_getvar xml_disable_dtd' | tr -d '[:space:]')
[ "$profiles" -gt 0 ] && [ "$chat_off" = "$profiles" ] && [ "$dtd" = true ] && log "text messages off on all $profiles SIP profiles, DTDs off" \
  || { log "FAIL: text messages off on $chat_off of $profiles SIP profiles, xml_disable_dtd is '$dtd': do not use this engine (docs/ENGINE-CHAT-OFF.md)"; exit 1; }

for v in ice_verify_message_integrity=true rtp_dtls_client_cert_verify_mode=fingerprint; do
  [ "$(fs_cli -x "global_getvar ${v%%=*}" | tr -d '[:space:]')" = "${v#*=}" ] || { log "FAIL: $v is not on: an app call's sound can be taken over (docs/ENGINE-UPGRADE.md, 1c)"; exit 1; }
done
log "app sound protected; before a customer's app uses this engine, test Firefox, Safari and Android (docs/ENGINE-UPGRADE.md, 1c)"

[ "$(nft -s list table inet vox_guard)" = "$guard_before" ] && log "vox_guard unchanged" || log "WARNING: vox_guard changed"
freeswitch -version
[ "$(git -C /usr/src/freeswitch-1.11 rev-parse HEAD)" = $FREESWITCH_COMMIT ] || { echo "FreeSWITCH was not built from $FREESWITCH_COMMIT"; exit 1; }
for s in freeswitch postgresql nginx php8.2-fpm fail2ban event_guard; do echo "$s: $(systemctl is-active $s)"; done
fs_cli -x 'sofia status' | grep -E 'profile|gateway'
psql --version
df -h /
log "done"
