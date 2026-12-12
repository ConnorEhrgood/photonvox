#!/usr/bin/env bash
# The dev PhotonVox on LXC 800 (docker-compose.dev-lxc.yml): for other products' integration tests, never production.
#   scripts/dev-stack.sh up       ship this commit (git archive) to /root/vox-dev, make its .env once (secrets made there, never printed), start
#   scripts/dev-stack.sh seed     the test organization, a phone system with a door on the staging engine, published; prints a new PhotonEntry
#                                 token once (staging's adapter login and agent secret go on standard input, never a command line)
#   scripts/dev-stack.sh seed-a1  A1's staging test organization (api/scripts/dev_a1_seed.py; docs/A1-PLAN.md §12.7): the staging instance's
#                                 vox-gateway set and proved, "A1 test" (a1.vox.test) published with app lines, its registry pushed. Then the
#                                 desk phones' SIP passwords go from the API straight into ~/.config/photonvox/a1-phones.json here (0600), never
#                                 printed. Needs gateway/install.sh done first (its ~/.config/photonvox/gateway-10.10.0.60.secret goes on standard
#                                 input, with staging's adapter login and agent secret, as `seed` does; never a command line). Optional:
#                                 ~/.config/photonvox/a1-subjects.json, {"u-ada": "<dev Zitadel subject>", "admin": "…"}, so those people sign in
#   scripts/dev-stack.sh seed-s5  Step 5's staging test organization (api/scripts/dev_s5_seed.py; docs/STEP5-STAGING.md S5): "Step 5 test"
#                                 (s5.vox.test) on the staging instance, two sites, an owner to mail, its alert settings, published. Staging's
#                                 adapter login and agent secret go on standard input, as `seed` does
#   scripts/dev-stack.sh status | down    (down removes only this project's containers, volume and image; nothing global is pruned)
set -euo pipefail
cd "$(dirname "$0")/.."
HOST=lxc800 DIR=/root/vox-dev
C="cd $DIR && docker compose -f docker-compose.yml -f docker-compose.dev-lxc.yml"
case "${1:-}" in
  up)
    git archive --format=tar HEAD api docker-compose.yml docker-compose.dev-lxc.yml | ssh $HOST "mkdir -p $DIR && cd $DIR && rm -rf api && tar -xf -"
    ssh $HOST "cd $DIR && [ -f .env ] || (umask 077; {
      echo POSTGRES_PASSWORD=\$(openssl rand -hex 24); echo APP_DB_PASSWORD=\$(openssl rand -hex 24); echo SYSTEM_DB_PASSWORD=\$(openssl rand -hex 24)
      echo SECRETS_KEY=\$(python3 -c 'import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())')
      echo ENVIRONMENT=development; echo DB_HOST=photonvox-dev-db-1
      echo OIDC_ISSUER=http://10.10.0.80:8085; echo OIDC_AUDIENCE=399486252065226755; echo OIDC_WEB_CLIENT_ID=399486252400836611
      echo CORS_ORIGINS=http://localhost:5183; } > .env)"
    ssh $HOST "$C up -d --build db migrate api" 2>&1 | grep -vE "^ *(#|=>)" | tail -5
    ssh $HOST "curl -s -m 5 http://10.10.0.80:8113/healthz; echo" ;;
  seed)
    { sed -e '1s|^|postgresql+psycopg://photonvox_adapter:|' -e '1s|$|@10.10.0.60:5432/fusionpbx|' ~/.config/photonvox/staging-adapter.pass
      cat ~/.config/photonvox/agent-10.10.0.60.secret; cat api/scripts/dev_entry_seed.py; } \
      | ssh $HOST "$C exec -T api python -c 'import sys; url = sys.stdin.readline().strip(); secret = sys.stdin.readline().strip(); exec(sys.stdin.read(), {\"__name__\": \"seed\", \"URL\": url, \"SECRET\": secret})'" ;;
  seed-s5)
    { sed -e '1s|^|postgresql+psycopg://photonvox_adapter:|' -e '1s|$|@10.10.0.60:5432/fusionpbx|' ~/.config/photonvox/staging-adapter.pass
      cat ~/.config/photonvox/agent-10.10.0.60.secret; cat api/scripts/dev_s5_seed.py; } \
      | ssh $HOST "$C exec -T api python -c 'import sys; url = sys.stdin.readline().strip(); secret = sys.stdin.readline().strip(); exec(sys.stdin.read(), {\"__name__\": \"seed\", \"URL\": url, \"SECRET\": secret})'" ;;
  seed-a1)
    CONF=~/.config/photonvox GW=~/.config/photonvox/gateway-10.10.0.60.secret SUBJECTS=~/.config/photonvox/a1-subjects.json
    [ -f "$GW" ] || { echo "no $GW: install the gateway on staging first (gateway/install.sh), which makes it" >&2; exit 1; }
    [ ! -f "$SUBJECTS" ] || python3 -c 'import json, sys; d = json.load(open(sys.argv[1])); assert isinstance(d, dict) and all(isinstance(v, str) for v in d.values())' "$SUBJECTS" \
      || { echo "$SUBJECTS must be one JSON object of user key -> subject" >&2; exit 1; }
    # inputs <mode>: what the seed reads before its code, one line each, then the code (never on a command line)
    inputs() {
      sed -e '1s|^|postgresql+psycopg://photonvox_adapter:|' -e '1s|$|@10.10.0.60:5432/fusionpbx|' "$CONF/staging-adapter.pass"
      cat "$CONF/agent-10.10.0.60.secret"; head -n 1 "$GW"
      if [ -f "$SUBJECTS" ]; then python3 -c 'import json, sys; print(json.dumps(json.load(open(sys.argv[1]))))' "$SUBJECTS"; else echo '{}'; fi
      echo "$1"; cat api/scripts/dev_a1_seed.py
    }
    RUN="$C exec -T api python -c 'import sys; g = {\"__name__\": \"seed\"}
for k in (\"URL\", \"SECRET\", \"GATEWAY_SECRET\", \"SUBJECTS\", \"MODE\"): g[k] = sys.stdin.readline().strip()
exec(sys.stdin.read(), g)'"
    inputs seed | ssh $HOST "$RUN"
    # The desk phones' passwords: from the API straight into a 0600 file here (written whole, then moved), never on a terminal.
    (umask 077; inputs phones | ssh $HOST "$RUN" > "$CONF/a1-phones.json.new") \
      && python3 -c 'import json, sys; d = json.load(open(sys.argv[1])); assert sorted(d) == ["201", "202", "204"] and all(d.values())' "$CONF/a1-phones.json.new" \
      && mv "$CONF/a1-phones.json.new" "$CONF/a1-phones.json" \
      || { rm -f "$CONF/a1-phones.json.new"; echo "the desk phones' passwords were not written (the reason is above)" >&2; exit 1; }
    echo "desk phones 201, 202 and 204: their SIP passwords are in $CONF/a1-phones.json (0600), for engine/staging/prove-apps.sh" ;;
  status) ssh $HOST "$C ps --format '{{.Name}} {{.Status}}'; docker ps --filter label=com.photonvox.owner=photonvox-dev --format '{{.Names}} {{.Label \"com.photonvox.owner\"}}'" ;;
  down) ssh $HOST "$C down -v --remove-orphans && docker rmi photonvox-api:devstack >/dev/null 2>&1; rm -rf $DIR" ;;
  *) echo "usage: scripts/dev-stack.sh up | seed | seed-s5 | seed-a1 | status | down" >&2; exit 2 ;;
esac
