#!/usr/bin/env bash
# Scratch engines on LXC 800: disposable FusionPBX 5.5.12 / FreeSWITCH 1.11.1 containers (engine/scratch/Dockerfile; docs/ENGINE.md).
# Run from the runner. Everything lives in /root/vox-scratch on LXC 800; containers are vox-scratch-<name> on the network vox-scratch,
# labeled com.photonvox.owner=vox-scratch; ports are published on LXC 800's localhost only. Never prunes anything globally; never production.
#   scratch.sh fetch-switch                       FreeSWITCH's binaries, modules, libraries and 8 kHz sounds from staging (read only there)
#   scratch.sh build                              the image photonvox-scratch-engine:5.5.12 (about 1 GB)
#   scratch.sh up <name> <pg port> <agent port> [VAR=value ...]   a fresh engine (SCRATCH_SWITCH=0: no FreeSWITCH); on the network
#                                                 SCRATCH_NETWORK (default vox-scratch) at SCRATCH_IP when given
#   scratch.sh net <network> <subnet> [internal]  a network of ours with a fixed subnet (for engines and SIPp at fixed addresses);
#                                                 "internal": no way out of it at all (a restore drill's target: never a carrier)
#                                                 (SCRATCH_PORTS=0 for an engine on it: nothing published)
#   scratch.sh down <name> | clean [--image]       remove one | all of ours (and the image)
#   scratch.sh x <name> <command...>              a command in the engine, as root
#   scratch.sh sql <name> <sql>                   psql as postgres on fusionpbx (-qtAX)
#   scratch.sh defaults <name> [root]             FusionPBX's upgrade.php --defaults in it (as www-data, or as root)
#   scratch.sh agent <name>                       this repository's vox-agent into a running engine, restarted
#   scratch.sh tunnel <local pg> <local agent> <pg port> <agent port>   an SSH tunnel from the runner (prints its pid)
set -euo pipefail
HOST="${SCRATCH_HOST:-lxc800}"
DIR=/root/vox-scratch
IMAGE=photonvox-scratch-engine:5.5.12
LABEL=com.photonvox.owner=vox-scratch
NET=${SCRATCH_NETWORK:-vox-scratch}
cd "$(dirname "$0")/../.."
case "$HOST" in prod|*144.202.2.169*|*10.10.0.21*|*10.10.0.60*) echo "refused: $HOST is not LXC 800" >&2; exit 1;; esac
R() { ssh "$HOST" "$@"; }
name_ok() { [[ ${1:-} =~ ^[a-z0-9-]{1,20}$ ]] || { echo "refused: a name is [a-z0-9-]{1,20}" >&2; exit 2; }; }

case "${1:-}" in
  fetch-switch)
    R "mkdir -p $DIR/build"
    ssh -i ~/.ssh/vox_staging root@10.10.0.60 'cd / && tar czf - usr/bin/freeswitch usr/bin/fs_cli usr/bin/fs_encode usr/bin/fs_ivrd usr/bin/fs_tts \
      usr/bin/gentls_cert usr/bin/tone2wav usr/lib/libfreeswitch.so usr/lib/libfreeswitch.so.1 usr/lib/libfreeswitch.so.1.0.0 usr/lib/libks2.so \
      usr/lib/libks2.so.2 usr/lib/freeswitch $(ls -d usr/local/lib/libsofia-sip-ua.so* usr/local/lib/libspandsp.so*) usr/share/freeswitch/fonts \
      usr/share/freeswitch/grammar $(ls -d usr/share/freeswitch/sounds/en/us/callie/*/8000) usr/share/freeswitch/sounds/music/default/8000' \
      | R "cat > $DIR/build/freeswitch-1.11.1-staging.tgz && ls -l $DIR/build/freeswitch-1.11.1-staging.tgz" ;;
  build)
    R "test -s $DIR/build/freeswitch-1.11.1-staging.tgz" || { echo "fetch-switch first" >&2; exit 1; }
    tar -C engine/scratch -cf - Dockerfile install.sh entrypoint.sh | R "tar -C $DIR/build -xf -"
    scp -q agent/vox_agent.py "$HOST:$DIR/build/vox_agent.py"
    R "cd $DIR/build && docker build -q --label $LABEL -t $IMAGE ." ;;
  up)
    name_ok "${2:-}"; name=$2 pg=${3:?pg port} ag=${4:?agent port}; shift 4
    envs=""; for e in "$@"; do [[ $e =~ ^SCRATCH_[A-Z_]+=[A-Za-z0-9._/+-]*$ ]] || { echo "refused: $e" >&2; exit 2; }; envs+=" -e $e"; done
    R "docker network inspect $NET > /dev/null 2>&1 || docker network create --label $LABEL $NET > /dev/null
       docker run -d --name vox-scratch-$name --hostname vox-scratch-$name --label $LABEL --network $NET ${SCRATCH_IP:+--ip $SCRATCH_IP} --memory 1g \
         $([ "${SCRATCH_PORTS:-1}" = 0 ] || echo "-p 127.0.0.1:$pg:5432 -p 127.0.0.1:$ag:8780") $envs $IMAGE > /dev/null
       for i in \$(seq 1 60); do docker exec vox-scratch-$name runuser -u postgres -- pg_isready -q -d fusionpbx 2>/dev/null && break; sleep 1; done
       docker exec vox-scratch-$name runuser -u postgres -- pg_isready -d fusionpbx" ;;
  net)   [[ ${2:-} =~ ^vox-scratch(-[a-z0-9]+)?$ && ${3:-} =~ ^[0-9./]+$ ]] || { echo "refused: net vox-scratch[-name] <subnet>" >&2; exit 2; }
         R "docker network inspect $2 > /dev/null 2>&1 || docker network create --label $LABEL --subnet $3 $([ "${4:-}" = internal ] && echo --internal) $2 > /dev/null" ;;
  down)  name_ok "${2:-}"; R "docker rm -f vox-scratch-$2 > /dev/null 2>&1 || true" ;;
  clean) R "ids=\$(docker ps -aq --filter label=$LABEL); [ -z \"\$ids\" ] || docker rm -f \$ids > /dev/null
            for n in \$(docker network ls -q --filter label=$LABEL); do docker network rm \$n > /dev/null 2>&1 || true; done"
         if [ "${2:-}" = --image ]; then R "docker rmi $IMAGE > /dev/null 2>&1 || true"; fi ;;
  x)     name_ok "${2:-}"; name=$2; shift 2; R "docker exec -i vox-scratch-$name $(printf '%q ' "$@")" ;;
  sql)   name_ok "${2:-}"; R "docker exec -i vox-scratch-$2 runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 -c $(printf '%q' "$3")" ;;
  defaults)   # FusionPBX's upgrade.php --defaults, as www-data (as vox-agent ran it) or, with "root", as root (as the install does)
         name_ok "${2:-}"
         if [ "${3:-}" = root ]; then R "docker exec -w /var/www/fusionpbx vox-scratch-$2 php core/upgrade/upgrade.php --defaults"
         else R "docker exec -w /var/www/fusionpbx -u www-data vox-scratch-$2 php core/upgrade/upgrade.php --defaults"; fi ;;
  agent) name_ok "${2:-}"
         scp -q agent/vox_agent.py "$HOST:$DIR/vox_agent.py"
         R "docker cp $DIR/vox_agent.py vox-scratch-$2:/opt/vox-agent/vox_agent.py && docker exec vox-scratch-$2 bash -c '
              pkill -f ^python3.*vox_agent || true; sleep 0.5
              ( set -a; . /etc/vox-agent.env; set +a; exec setsid runuser -u www-data -- python3 /opt/vox-agent/vox_agent.py ) >> /var/log/vox-agent.log 2>&1 < /dev/null &
              sleep 1; pgrep -f ^python3.*vox_agent > /dev/null && echo agent restarted'" ;;
  tunnel)     # one per port pair: an existing one is used again
    pgrep -f "ssh -N -f -o ExitOnForwardFailure=yes -L ${2:?}:127.0.0.1:${4:?} " > /dev/null \
      || ssh -N -f -o ExitOnForwardFailure=yes -L "$2:127.0.0.1:$4" -L "${3:?}:127.0.0.1:${5:?}" "$HOST"
    pgrep -n -f "ssh -N -f -o ExitOnForwardFailure=yes -L $2:127.0.0.1:$4 " ;;
  *) sed -n 2,18p "$0"; exit 2 ;;
esac
