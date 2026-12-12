#!/bin/bash
# A scratch engine's processes (no systemd in the container): PostgreSQL, then FreeSWITCH and vox-agent as www-data, as on the engines.
#   SCRATCH_SWITCH=0      no FreeSWITCH (database-only proofs: upgrade.php's effects, the add-domain guard, the grants)
#   SCRATCH_AGENT=0       no vox-agent
#   SCRATCH_AGENT_OPERATIONS, SCRATCH_AGENT_DOMAINS   its VOX_AGENT_OPERATIONS and VOX_AGENT_DOMAINS ("+" between names: scratch.sh's
#                         pattern has no comma), written at the first start
# PostgreSQL also listens on the container's address for the harness (scratch.sh tunnels to it): only the photonvox_* roles, by password.
# vox-agent's secret is made at the first start into /etc/vox-agent.env (root:www-data 0640), as agent/install.sh does on an engine.
set -euo pipefail
conf=/etc/postgresql/18/main
if ! grep -q photonvox-scratch "$conf/pg_hba.conf"; then
  echo "listen_addresses = '*'" >> "$conf/postgresql.conf"
  printf '%s\n' "host    fusionpbx       /^photonvox_    0.0.0.0/0               scram-sha-256    # photonvox-scratch" >> "$conf/pg_hba.conf"
fi
pg_ctlcluster 18 main start

if [ "${SCRATCH_SWITCH:-1}" = 1 ]; then
  mkdir -p /var/run/freeswitch && chown -R www-data:www-data /var/lib/freeswitch /var/log/freeswitch /etc/freeswitch /usr/share/freeswitch /var/run/freeswitch
  /usr/bin/freeswitch -u www-data -g www-data -ncwait -nonat > /var/log/freeswitch/console.log 2>&1
fi

if [ "${SCRATCH_AGENT:-1}" = 1 ]; then
  if [ ! -s /etc/vox-agent.env ]; then
    umask 027
    { echo "VOX_AGENT_SECRET=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')"; echo "VOX_AGENT_BIND=0.0.0.0:8780"
      [ -z "${SCRATCH_AGENT_OPERATIONS:-}" ] || echo "VOX_AGENT_OPERATIONS=${SCRATCH_AGENT_OPERATIONS//+/,}"
      [ -z "${SCRATCH_AGENT_DOMAINS:-}" ] || echo "VOX_AGENT_DOMAINS=${SCRATCH_AGENT_DOMAINS//+/,}"; } > /etc/vox-agent.env
    chown root:www-data /etc/vox-agent.env
  fi
  install -d -o www-data -g www-data -m 700 /var/lib/vox-agent        # the unit's StateDirectory on an engine
  ( set -a; . /etc/vox-agent.env; set +a; exec runuser -u www-data -- python3 /opt/vox-agent/vox_agent.py ) >> /var/log/vox-agent.log 2>&1 &
fi

trap 'pg_ctlcluster 18 main stop; exit 0' TERM INT
sleep infinity & wait
