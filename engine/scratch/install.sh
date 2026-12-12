#!/bin/sh
# The FusionPBX install script's database and finishing steps (debian/resources/postgresql.sh and finish.sh at 1d4100b), run once while the
# scratch image is built. Differences, all because this is a container without systemd: PostgreSQL is started with pg_ctlcluster, the steps
# that restart services are left out, and `upgrade.php --services` (which copies systemd units) is run but may find no systemd. The install
# domain is named after a documentation address, as the script names it after the machine's address. Nothing here is ever a production value.
set -eu
DOMAIN=${SCRATCH_INSTALL_DOMAIN:-192.0.2.10}
FPBX=/var/www/fusionpbx
cd /tmp

# postgresql.sh: the cluster (made by the package), md5 for local logins, the database and its superuser role.
pg_ctlcluster 18 main start
sed -i /etc/postgresql/18/main/pg_hba.conf -e '/^#/!s/scram-sha-256/md5/g'
pg_ctlcluster 18 main reload
password=$(dd if=/dev/urandom bs=1 count=20 2>/dev/null | base64 | sed 's/[=\+//]//g')
runuser -u postgres -- psql -q -c "CREATE DATABASE fusionpbx;"
runuser -u postgres -- psql -q -c "CREATE ROLE fusionpbx WITH SUPERUSER LOGIN PASSWORD '$password';"
runuser -u postgres -- psql -q -c "GRANT ALL PRIVILEGES ON DATABASE fusionpbx to fusionpbx;"

# finish.sh
export PGPASSWORD=$password
mkdir -p /etc/fusionpbx
cp /usr/src/fusionpbx-install.sh/debian/resources/fusionpbx/config.conf /etc/fusionpbx
sed -i /etc/fusionpbx/config.conf -e "s:{database_host}:127.0.0.1:" -e "s:{database_name}:fusionpbx:" -e "s:{database_username}:fusionpbx:" \
  -e "s:{database_password}:$password:"
# FreeSWITCH runs during the install, as it does under the install script (started by its service before finish.sh): FusionPBX's switch
# app reads FreeSWITCH's folders through the event socket into its settings (switch/storage, switch/voicemail, switch/scripts...); without it
# they stay empty, voicemail has no folder and --defaults copies no scripts.
/usr/bin/freeswitch -u www-data -g www-data -ncwait -nonat > /var/log/freeswitch/install-console.log 2>&1
cd $FPBX && php $FPBX/core/upgrade/upgrade.php --schema > /var/log/scratch-install.log 2>&1
domain_uuid=$(php $FPBX/resources/uuid.php)
psql -q --host=127.0.0.1 --username=fusionpbx -d fusionpbx -c "insert into v_domains (domain_uuid, domain_name, domain_enabled) values('$domain_uuid', '$DOMAIN', 'true');"
cd $FPBX && php $FPBX/core/upgrade/upgrade.php --defaults >> /var/log/scratch-install.log 2>&1
user_uuid=$(php $FPBX/resources/uuid.php); user_salt=$(php $FPBX/resources/uuid.php)
user_password=$(dd if=/dev/urandom bs=1 count=20 2>/dev/null | base64 | sed 's/[=\+//]//g')
password_hash=$(php -r "echo md5('$user_salt$user_password');")
psql -q --host=127.0.0.1 --username=fusionpbx -d fusionpbx -t -c "insert into v_users (user_uuid, domain_uuid, username, password, salt, user_enabled) values('$user_uuid', '$domain_uuid', 'admin', '$password_hash', '$user_salt', 'true');"
group_uuid=$(psql --host=127.0.0.1 --username=fusionpbx -d fusionpbx -qtAX -c "select group_uuid from v_groups where group_name = 'superadmin';")
user_group_uuid=$(php $FPBX/resources/uuid.php)
psql -q --host=127.0.0.1 --username=fusionpbx -d fusionpbx -c "insert into v_user_groups (user_group_uuid, domain_uuid, group_name, group_uuid, user_uuid) values('$user_group_uuid', '$domain_uuid', 'superadmin', '$group_uuid', '$user_uuid');"
xml_cdr_username=$(dd if=/dev/urandom bs=1 count=20 2>/dev/null | base64 | sed 's/[=\+//]//g')
xml_cdr_password=$(dd if=/dev/urandom bs=1 count=20 2>/dev/null | base64 | sed 's/[=\+//]//g')
sed -i /etc/freeswitch/autoload_configs/xml_cdr.conf.xml -e "s:{v_http_protocol}:http:" -e "s:{domain_name}:127.0.0.1:" -e "s:{v_project_path}::" \
  -e "s:{v_user}:$xml_cdr_username:" -e "s:{v_pass}:$xml_cdr_password:"
cd $FPBX && php $FPBX/core/upgrade/upgrade.php --defaults >> /var/log/scratch-install.log 2>&1
cd $FPBX && php $FPBX/core/upgrade/upgrade.php --permissions >> /var/log/scratch-install.log 2>&1
mkdir -p /var/run/fusionpbx && chown -R www-data:www-data /var/run/fusionpbx
cd $FPBX && php $FPBX/core/upgrade/upgrade.php --services >> /var/log/scratch-install.log 2>&1 || echo "upgrade.php --services: no systemd here (expected)"
chmod 664 /etc/fusionpbx/config.conf
psql -qtAX --host=127.0.0.1 --username=fusionpbx -d fusionpbx -c "select 'switch settings: ' || count(*) filter (where default_setting_value like '/%') || ' of ' || count(*) || ' set' from v_default_settings where default_setting_category = 'switch'"
unset PGPASSWORD

/usr/bin/fs_cli -x "fsctl shutdown" > /dev/null 2>&1 || true
for i in $(seq 1 20); do pgrep -x freeswitch > /dev/null || break; sleep 1; done
# What the services would have done at their first start: FreeSWITCH's files owned by www-data (its unit's ExecStartPre).
chown -R www-data:www-data /var/lib/freeswitch /var/log/freeswitch /etc/freeswitch /usr/share/freeswitch /var/run/freeswitch /var/cache/fusionpbx
pg_ctlcluster 18 main stop
echo "installed: domain $DOMAIN, $(cat /usr/src/fusionpbx.rev | head -1)"
