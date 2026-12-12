#!/usr/bin/env bash
# Step 5's staging verification (docs/STEP5-STAGING.md S5, S6): the Step 5 test organization's phones (api/scripts/dev_s5_seed.py), as SIPp
# on LXC 800 that registers like a phone and answers SIP OPTIONS (sim/scenarios.py, the demo simulator's scenarios), one container per group
# so that `docker pause` is a pulled cable or a site's lost uplink:
#   a301  extension 301 alone                     S5: one site-A phone's cable
#   a     302, 303 and the door station 350       the rest of site A
#   b     321 and 322                             S6: site B's uplink
# Each registers its phones for 600 s and again every 300 s, and answers INVITE and OPTIONS on port 5200. They sit on the demo simulator's
# routed network (vox-demo-sim-phones, 172.31.61.0/29), whose route CT 610 already has, so the engine sees a phone (not its carrier) and
# asks for its password, and nothing changes on the engine. The image is the simulator's (photonvox-demo-sim:2: SIPp 3.6.1, python3 and
# sim/scenarios.py), so `scripts/demo-sim.sh up` must have built it (S2). Never the demo's domain, a customer's or the live engine.
#   phones.sh up [ip ip ip]     the SIP passwords straight from the engine into mode-600 files on LXC 800 (never printed), then the three
#                               containers (default addresses 172.31.61.4, .5, .6; each checked free first), then waits for every phone
#                               to register (sofia's registrations of s5.vox.test)
#   phones.sh pull <group>      docker pause; prints the time (UTC, to the second) to measure from
#   phones.sh plug <group>      docker unpause; prints the time
#   phones.sh wait <extension> <state> [since epoch]
#                               polls the dev stack's stored state of that endpoint every 2 s until it reads <state> (endpoint_status:
#                               working, offline, unknown...), printing each change with the seconds since <since> (default: now)
#   phones.sh site <site> <state> [since epoch]
#                               the same for a site's state as the monitor last judged it (instance_health.rules_state: outage, ok...)
#   phones.sh status | down     what runs and what is registered | stop and remove the containers and the password files
set -euo pipefail
cd "$(dirname "$0")/../../.."
HOST=lxc800 ENGINE=10.10.0.60 DOMAIN=s5.vox.test NET=vox-demo-sim-phones IMAGE=photonvox-demo-sim:2
# The phones sit on LXC 800's own address, as the demo's do (a routed Docker network has two traps found in S5, 2026-12-12: inbound traffic
# is blocked unless the port is published, and staging then treats the private address as behind NAT and pings the REGISTER's source port).
HOSTIP=10.10.0.80
DIR=/root/vox-test/step5-phones LABEL=com.photonvox.owner=vox-step5-phones
GROUPS_=(a301 a b)
declare -A PHONES=([a301]="301" [a]="302 303 350" [b]="321 322")
S() { ssh -i ~/.ssh/vox_staging root@$ENGINE "$@"; }
PSQL="cd /tmp && runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1"
DB="cd /root/vox-dev && docker compose -f docker-compose.yml -f docker-compose.dev-lxc.yml exec -T db psql -U photonvox -d photonvox -qtAX"
group() { [[ " ${GROUPS_[*]} " == *" $1 "* ]] || { echo "a group: ${GROUPS_[*]}" >&2; exit 2; }; }
now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
registered() {  # the Step 5 domain's extensions registered on internal, as vox-agent's `live` reads them (never an address), one a line
  S "fs_cli -x 'sofia xmlstatus profile internal reg'" | python3 -c '
import sys, xml.etree.ElementTree as ET
text = sys.stdin.read().strip()
users = [(r.findtext("user") or "").partition("@") for r in ET.fromstring(text or "<profile/>").iter("registration")]
print("\n".join(sorted({u for u, _, realm in users if realm == sys.argv[1] and u})))' "$DOMAIN"
}

case "${1:-}" in
  up)
    shift; IPS=("${@:-}"); [ -n "${IPS[0]:-}" ] || IPS=(172.31.61.4 172.31.61.5 172.31.61.6)
    [ ${#IPS[@]} = 3 ] || { echo "three addresses on $NET, or none for the defaults" >&2; exit 2; }
    [ "$(S "$PSQL -c \"select count(*) from v_domains where domain_name = '$DOMAIN'\"")" = 1 ] \
      || { echo "$DOMAIN is not on the engine: scripts/dev-stack.sh seed-s5 first" >&2; exit 1; }
    ssh $HOST "docker image inspect $IMAGE > /dev/null" || { echo "no $IMAGE on LXC 800: scripts/demo-sim.sh up first (S2)" >&2; exit 1; }
    used=$(ssh $HOST "docker network inspect $NET --format '{{range .Containers}}{{.IPv4Address}} {{end}}'")
    for ip in "${IPS[@]}"; do [[ " $used " != *" $ip/"* ]] || { echo "$ip is taken on $NET ($used): give three free addresses" >&2; exit 1; }; done
    ssh $HOST "mkdir -p -m 700 $DIR"
    i=0
    for g in "${GROUPS_[@]}"; do
      list=$(printf "'%s'," ${PHONES[$g]}); list=${list%,}
      # A line a phone, as SIPp reads it (scripts/demo-sim.sh writes the demo's the same way): never printed, never on a command line.
      S "$PSQL -c \"select e.extension || ';[authentication username=' || e.extension || ' password=' || e.password || ']' from v_extensions e
           join v_domains d using (domain_uuid) where d.domain_name = '$DOMAIN' and e.extension in ($list) order by 1\"" \
        | ssh $HOST "umask 077; { echo SEQUENTIAL; cat; } > $DIR/$g.csv; chown 65534:65534 $DIR/$g.csv
            echo \"$g: \$(grep -c ';' $DIR/$g.csv) of $(echo ${PHONES[$g]} | wc -w) phones\""
      ip=$HOSTIP; ans=$((5301 + i)); reg=$((5311 + i)); i=$((i + 1)); n=$(echo ${PHONES[$g]} | wc -w)
      ssh $HOST "docker rm -f vox-step5-$g > /dev/null 2>&1; docker run -d --name vox-step5-$g --label $LABEL --network host \
        --read-only --tmpfs /run/s5:size=4m,mode=0700,uid=65534,gid=65534 --user 65534:65534 --cap-drop ALL \
        --security-opt no-new-privileges:true --memory 48m --cpus 0.1 -v $DIR/$g.csv:/config/phones.csv:ro \
        --entrypoint sh $IMAGE -c 'set -e; cd /run/s5
          python3 -c \"import sys; sys.path.insert(0, \\\"/sim\\\"); import scenarios; scenarios.write(\\\"scn\\\", \\\"/sim/tone-ulaw.wav\\\")\"
          sipp -nostdin -sf scn/sim-answer.xml -i $HOSTIP -p $ans > /dev/null 2>&1 &
          while :; do sipp -nostdin -sf scn/sim-register.xml -inf /config/phones.csv -m $n -r 5 -i $HOSTIP -p $reg -set domain $DOMAIN \
            -set contact_port $ans -timeout 60s $ENGINE:5060 > /dev/null 2>&1 || echo \"registration failed: again in 300 s\"; sleep 300; done'" > /dev/null
      echo "vox-step5-$g on $ip:$ans: ${PHONES[$g]}"
    done
    for _ in $(seq 1 20); do
      got=$(registered | tr '\n' ' '); [ "$got" = "301 302 303 321 322 350 " ] && { echo "registered: $got"; exit 0; }; sleep 3
    done
    echo "not every phone registered (registered: ${got:-none}); phones.sh status, and docker logs vox-step5-<group> on LXC 800" >&2; exit 1 ;;
  pull) group "${2:-}"; ssh $HOST "docker pause vox-step5-$2" > /dev/null; echo "pulled $2 at $(now) ($(date +%s))" ;;
  plug) group "${2:-}"; ssh $HOST "docker unpause vox-step5-$2" > /dev/null; echo "plugged $2 back at $(now) ($(date +%s))" ;;
  wait|site)
    what=$1 key=${2:?} want=${3:?}; t0=${4:-$(date +%s)}; last=""; NAME='^[A-Za-z0-9][A-Za-z0-9 _-]*$'
    [[ $key =~ $NAME && $want =~ ^[a-z_]+$ && $t0 =~ ^[0-9]+$ ]] || { echo "an extension or site name, a state, epoch seconds" >&2; exit 2; }
    if [ "$what" = wait ]; then
      q="select e.state || coalesce(' (' || e.reason || ')', '') || ' since ' || to_char(e.state_since at time zone 'UTC', 'HH24:MI:SS') from endpoint_status e
         join phone_system p on p.id = e.phone_system_id where p.domain_name = '$DOMAIN' and e.extension = '$key' and e.removed_at is null"
    else
      q="select coalesce(h.rules_state->'sites'->>(select s.id::text from site s join phone_system p on p.tenant_id = s.tenant_id
         where p.domain_name = '$DOMAIN' and s.name = '$key'), 'not judged yet') from instance_health h
         join phone_system p on p.instance_id = h.instance_id where p.domain_name = '$DOMAIN'"
    fi
    while :; do
      st=$(ssh $HOST "$DB -c \"$q\"" | tr -d '\r'); el=$(( $(date +%s) - t0 ))
      [ "$st" = "$last" ] || { echo "+${el}s $st"; last=$st; }
      [[ $st == "$want"* ]] && exit 0
      [ $el -lt 900 ] || { echo "not $want after 900 s" >&2; exit 1; }
      sleep 2
    done ;;
  status)
    ssh $HOST "docker ps -a --filter label=$LABEL --format '{{.Names}} {{.Status}}'"
    echo "registered on the engine: $(registered | tr '\n' ' ')" ;;
  down)
    ssh $HOST "ids=\$(docker ps -aq --filter label=$LABEL); [ -z \"\$ids\" ] || docker rm -f \$ids > /dev/null; rm -rf $DIR"
    echo "removed; the engine forgets their registrations when they expire (600 s), or at once: fs_cli -x 'sofia profile internal flush_inbound_reg'" ;;
  *) sed -n '2,25p' "$0" >&2; exit 2 ;;
esac
