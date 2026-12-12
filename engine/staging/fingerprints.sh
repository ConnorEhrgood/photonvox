#!/usr/bin/env bash
# The staging engine's state, per domain, read only:   engine/staging/fingerprints.sh > before.txt   (later: ... > after.txt; diff them)
# One line per (table, owning domain): "db|<table>|<domain name or engine>|<rows>:<md5>", over EVERY table in FusionPBX's database (not only
# the ten PhotonVox writes, which app/engine/domains.py fingerprints itself), each row as the text of all its columns. A table with a
# domain_uuid is split by domain (a dial plan detail without one belongs to its dial plan's); a table without one is "engine". Then files:
# "files|recordings|<domain>|<files>:<md5>" (names, sizes and contents under /var/lib/freeswitch/recordings/<domain>), and
# "files|etc-freeswitch|engine|..." (FreeSWITCH's configuration). Nothing is printed but counts and hashes: no row, no secret.
# Left out, because they change by themselves while the engine runs (calls, the demo simulator, FusionPBX's queues and logs):
# call records, voicemail messages, the email and fax queues, FusionPBX's change log and its user logs (VOLATILE below). Used to prove that
# adding, publishing and removing a test domain leaves every other domain byte-identical (docs/ENGINE.md, "Staging now").
set -euo pipefail
STAGING="${STAGING:-root@10.10.0.60}"
KEY="${KEY:-$HOME/.ssh/vox_staging}"
ssh -i "$KEY" -o ConnectTimeout=10 "$STAGING" 'bash -s' <<'REMOTE'
set -euo pipefail
VOLATILE='^v_(xml_cdr.*|voicemail_messages|email_queue.*|fax_queue|fax_logs|fax_files|database_transactions|user_logs|emergency_logs|device_logs|conference_sessions|conference_session_details|transcribe_queue)$'
psql() { sudo -u postgres psql -d fusionpbx -qtAX "$@"; }
tables=$(psql -c "select table_name from information_schema.tables where table_schema = 'public' and table_type = 'BASE TABLE' order by 1" | grep -vE "$VOLATILE")
sql="select 'x' as t, '' as o, 0 as n, '' as h where false"
for t in $tables; do
  has=$(psql -c "select count(*) from information_schema.columns where table_schema = 'public' and table_name = '$t' and column_name = 'domain_uuid'")
  owner="'engine'"; join=""
  if [ "$has" = 1 ]; then
    owner="coalesce(cast(t.domain_uuid as text), 'engine')"
    [ "$t" = v_dialplan_details ] && { owner="coalesce(cast(coalesce(t.domain_uuid, p.domain_uuid) as text), 'engine')"; join=" left join v_dialplans p on p.dialplan_uuid = t.dialplan_uuid"; }
  fi
  sql+=" union all select '$t', $owner, count(*), md5(string_agg(md5(cast(t as text)), ',' order by md5(cast(t as text)))) from $t t$join group by 2"
done
psql -F'|' -c "select 'db', x.t, coalesce(d.domain_name, x.o), x.n || ':' || x.h from ($sql) x left join v_domains d on cast(d.domain_uuid as text) = x.o order by 2, 3"
cd /var/lib/freeswitch/recordings
for d in */; do
  d=${d%/}
  n=$(find "$d" -type f | wc -l)
  h=$( { find "$d" -printf '%y %m %u %s %p\n' | sort; find "$d" -type f -print0 | sort -z | xargs -0r sha256sum; } | md5sum | cut -c1-32)
  echo "files|recordings|$d|$n:$h"
done
n=$(find /etc/freeswitch -type f | wc -l)
h=$( { find /etc/freeswitch -printf '%y %m %u %s %p\n' | sort; find /etc/freeswitch -type f -print0 | sort -z | xargs -0r sha256sum; } | md5sum | cut -c1-32)
echo "files|etc-freeswitch|engine|$n:$h"
REMOTE
