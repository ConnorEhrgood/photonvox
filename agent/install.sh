#!/usr/bin/env bash
# Install or update vox-agent on an engine:   agent/install.sh <user@host> <ssh key> [bind address:port] [operations] [--gateway|--gateway-off]
#   e.g. agent/install.sh root@10.10.0.60 ~/.ssh/vox_staging 127.0.0.1:8780
#        agent/install.sh root@10.10.0.60 ~/.ssh/vox_staging 10.10.0.60:8780 status,cache/delete,check
#        agent/install.sh root@10.10.0.60 ~/.ssh/vox_staging --gateway          (A1, staging: vox-gateway may read `live`)
#        agent/install.sh root@10.10.0.60 ~/.ssh/vox_staging --rollback         the version that ran before, and its unit
# The new version goes beside the running one first (December audit, VOX-B-11): the engine's own Python must read it, and it must accept this
# engine's settings, before anything is swapped. The running version is then kept as vox_agent.py.prev (its unit as vox-agent.service.prev; the
# same version again keeps the older .prev). When the new one does not come up and listen, the old one is put back by itself, with the settings
# from before this run, and the run fails.
# When the host is given as an address, the machine that answers must hold that address.
# A first install makes the shared secret, kept on the engine in /etc/vox-agent.env (root:www-data, 0640) and on this machine in
# ~/.config/photonvox/agent-<host>.secret (0600) for registering the instance in PhotonVox (where it is sealed). It is never printed.
# An update (the engine already has /etc/vox-agent.env) keeps that file as it is: its secret, bind address, operations list
# (VOX_AGENT_OPERATIONS) and domains (VOX_AGENT_DOMAINS) all stay, and no local secret is needed. A bind address or operations list given
# on the command line replaces only that line, and is said so. (Audit VOX-B-7: an update once rewrote the file with the secret and bind
# only, which switched every operation back on.) The live engine's settings are tracked in engine/live/vox-agent-live.env.
# vox-gateway's own secret (docs/A1-PLAN.md D19, §12.4): `--gateway` sets VOX_AGENT_GATEWAY_SECRET and VOX_AGENT_GATEWAY_OPERATIONS=live in
# the engine's file, from ~/.config/photonvox/agent-gateway-<host>.secret on this machine (made once, 0600, never printed; vox-gateway's
# installer gives the same file to the gateway as its `agent-secret`). `--gateway-off` removes the two lines and keeps the local file.
# Without either, an update leaves those lines as they are. On the live engine (CT 600) `--gateway` is GATE A1a: Connor's go first.
# A secret file on this machine is checked before anything on the engine is touched, with the agent's own Config: one line of 32 or more
# letters, digits, '-' or '_', and the gateway's not the main one (checked again on the engine against its VOX_AGENT_SECRET before the line
# is written). An agent restarted with a secret it refuses stays down until someone fixes the file by hand; an empty gateway line would
# quietly turn the gateway off. The gateway may call only what VOX_AGENT_OPERATIONS also allows: without `live` there, `--gateway` warns.
set -euo pipefail
cd "$(dirname "$0")"
GATEWAY='' ROLLBACK=0 ARGS=()
for a in "$@"; do
  case $a in
    --gateway|--gateway-off)
      [ -z "$GATEWAY" ] || { echo "give --gateway or --gateway-off once" >&2; exit 2; }
      GATEWAY=$a ;;
    --rollback) ROLLBACK=1 ;;
    --*) echo "unknown option $a (known: --gateway, --gateway-off, --rollback)" >&2; exit 2 ;;
    *) ARGS+=("$a") ;;
  esac
done
set -- "${ARGS[@]}"
[ $# -ge 2 ] || { echo "usage: agent/install.sh <user@host> <ssh key> [bind address:port] [operations] [--gateway|--gateway-off]  or  <user@host> <ssh key> --rollback" >&2; exit 2; }
[ $ROLLBACK = 0 ] || { [ $# = 2 ] && [ -z "$GATEWAY" ]; } || { echo "--rollback changes no setting: give it alone, after the host and the key" >&2; exit 2; }
DEST=$1 KEY=$2 BIND=${3:-} OPS=${4:-}
HOST=${DEST#*@}
LOCAL=~/.config/photonvox/agent-$HOST.secret
GWLOCAL=~/.config/photonvox/agent-gateway-$HOST.secret
[[ -z "$BIND" || "$BIND" =~ ^[0-9.]+:[0-9]+$ ]] || { echo "bind must be address:port" >&2; exit 2; }
[[ -z "$OPS" || "$OPS" =~ ^[a-z/,-]+$ ]] || { echo "operations: a comma-separated list such as status,cache/delete,check" >&2; exit 2; }
python3 -c "import sys, vox_agent as v; v.Config({'VOX_AGENT_SECRET': 'x' * 32, 'VOX_AGENT_ESL_PASSWORD': 'x', **({'VOX_AGENT_OPERATIONS': sys.argv[1]} if sys.argv[1] else {})})" "$OPS"

# run <what>: on the engine. "swap" puts vox_agent.py.new (and the unit's) in place and keeps the running ones as .prev; "rollback" puts the
# .prev ones back and keeps the present ones as .prev. Both restart the agent and wait until it listens where its settings say; when it does
# not, both put back what ran before.
run() {
  ssh -i "$KEY" "$DEST" "WHAT=$1; $(cat <<'REMOTE'
set -euo pipefail
trap '' HUP PIPE      # a connection lost half way must not leave a version that does not start
d=/opt/vox-agent u=/etc/systemd/system/vox-agent.service
up() {
  local at; at=$(sed -n 's/^VOX_AGENT_BIND=//p' /etc/vox-agent.env | tail -n 1)
  systemctl daemon-reload; systemctl enable vox-agent > /dev/null 2>&1; systemctl restart vox-agent || return 1
  for i in 1 2 3 4 5 6 7 8 9 10; do
    sleep 1
    [ "$(systemctl is-active vox-agent)" = active ] && ss -H -ltn | awk '{ print $4 }' | grep -qxF -- "${at:-127.0.0.1:8780}" && return 0
  done
  return 1
}
said() { sed -n 's/^VERSION = "\([^"]*\)".*/\1/p' "$1" | head -n 1; }
if [ "$WHAT" = rollback ]; then
  [ -s $d/vox_agent.py.prev ] || { echo "there is no version from before on this engine ($d/vox_agent.py.prev): nothing was changed" >&2; exit 1; }
  cp -p $d/vox_agent.py.prev $d/vox_agent.py.new; cp -p $d/vox-agent.service.prev $d/vox-agent.service.new
fi
same=0; [ -f $d/vox_agent.py ] && cmp -s $d/vox_agent.py $d/vox_agent.py.new && cmp -s $u $d/vox-agent.service.new && same=1
had=0
if [ -f $d/vox_agent.py ]; then
  had=1; cp -p $d/vox_agent.py $d/vox_agent.py.was; cp -p $u $d/vox-agent.service.was
fi
chmod 644 $d/vox_agent.py.new $d/vox-agent.service.new
mv $d/vox_agent.py.new $d/vox_agent.py; mv $d/vox-agent.service.new $u
if up; then
  if [ $had = 1 ] && [ $same = 0 ]; then mv $d/vox_agent.py.was $d/vox_agent.py.prev; mv $d/vox-agent.service.was $d/vox-agent.service.prev
  else rm -f $d/vox_agent.py.was $d/vox-agent.service.was; fi
  rm -f /etc/vox-agent.env.before
  echo "active: vox-agent $(said $d/vox_agent.py)$([ -s $d/vox_agent.py.prev ] && echo "; before it: $(said $d/vox_agent.py.prev) (--rollback)" || true)"
  exit 0
fi
echo "FAIL  vox-agent $(said $d/vox_agent.py) did not come up and listen (journalctl -u vox-agent)" >&2 || true
[ $had = 1 ] || exit 1
mv $d/vox_agent.py $d/vox_agent.py.failed; mv $d/vox_agent.py.was $d/vox_agent.py; mv $d/vox-agent.service.was $u
[ ! -s /etc/vox-agent.env.before ] || { cat /etc/vox-agent.env.before > /etc/vox-agent.env; rm -f /etc/vox-agent.env.before; }      # its settings too: it may refuse the new ones
if up; then echo "the version that ran before, $(said $d/vox_agent.py), runs again; the new one is kept as vox_agent.py.failed" >&2
else echo "and the version from before does not come up either: look at its settings (/etc/vox-agent.env) now" >&2; fi
exit 1
REMOTE
)"
}

# The machine: an address given must be one of its own (a tunnel or a wrong entry in ssh's settings would otherwise go unseen).
if [[ "$HOST" =~ ^[0-9.]+$ ]]; then
  has=$(ssh -i "$KEY" "$DEST" 'hostname -I; hostname')
  grep -qwF -- "$HOST" <<<"$has" || { echo "$HOST: the machine that answers is $(tail -n 1 <<<"$has") and does not have that address; nothing was changed" >&2; exit 1; }
fi
if [ $ROLLBACK = 1 ]; then run rollback; exit 0; fi

# A secret file on this machine, made once and whole: written under another name and moved, so a run cut short never leaves it empty.
make_secret() {
  [ ! -f "$1" ] || return 0
  mkdir -p ~/.config/photonvox && chmod 700 ~/.config/photonvox
  (umask 077; python3 -c "import secrets; print(secrets.token_hex(32))" > "$1.new") && mv "$1.new" "$1"
}
# check_secret main|gateway <file>: the file's secret as the agent will take it from its line (never printed). A gateway secret is also
# compared with this machine's copy of the main one, when there is a usable one; the engine compares it with its own below.
check_secret() {
  python3 - "$1" "$2" "$LOCAL" <<'PY' || exit 2
import os, re, sys
import vox_agent as v
kind, path, main_path = sys.argv[1:]
def held(p):
    value = open(p).read().rstrip("\n")
    return value if re.fullmatch(r"[0-9A-Za-z_-]{32,}", value) else None
value = held(path)
if value is None:
    sys.exit(f"{path}: must hold one line of 32 or more letters, digits, '-' or '_' (this script makes 64 hex digits); fix or remove it")
main = value if kind == "main" else (held(main_path) if os.path.isfile(main_path) else None) or "." * 32
try:
    v.Config({"VOX_AGENT_SECRET": main, "VOX_AGENT_ESL_PASSWORD": "x", **({"VOX_AGENT_GATEWAY_SECRET": value} if kind == "gateway" else {})})
except SystemExit as e:
    sys.exit(f"{path}: {e}")
PY
}
# The gateway's secret is the runner's file; the engine compares it with its own VOX_AGENT_SECRET (when it has a file yet) before anything
# is written, reading the secret from the connection's input, never from a command line.
gateway_line() { printf 'VOX_AGENT_GATEWAY_SECRET=%s\n' "$(cat "$GWLOCAL")"; }
if [ "$GATEWAY" = --gateway ]; then
  make_secret "$GWLOCAL"
  check_secret gateway "$GWLOCAL"
  gateway_line | ssh -i "$KEY" "$DEST" "f=/etc/vox-agent.env; IFS= read -r line; [ -f \$f ] || exit 0
    main=\$(sed -n 's/^VOX_AGENT_SECRET=//p' \$f | tail -n 1)
    [ \"\${line#VOX_AGENT_GATEWAY_SECRET=}\" != \"\$main\" ] || { echo 'the gateway secret equals this engine VOX_AGENT_SECRET' >&2; exit 3; }" \
    || { echo "$HOST: $GWLOCAL was refused (the reason is above): nothing on the engine was changed" >&2; exit 2; }
fi

# The new version beside the running one, read by the engine's own Python, before any setting changes.
ssh -i "$KEY" "$DEST" 'mkdir -p /opt/vox-agent'
scp -q -i "$KEY" vox_agent.py "$DEST:/opt/vox-agent/vox_agent.py.new"
scp -q -i "$KEY" vox-agent.service "$DEST:/opt/vox-agent/vox-agent.service.new"
SHA=$(sha256sum vox_agent.py | cut -c1-64)
ssh -i "$KEY" "$DEST" "f=/opt/vox-agent/vox_agent.py.new; echo '$SHA  '\$f | sha256sum -c --quiet - && python3 -B -c 'import sys; compile(open(sys.argv[1]).read(), sys.argv[1], \"exec\")' \$f" \
  || { echo "$HOST: the new version did not arrive whole, or this engine's Python cannot read it (above); the running agent is untouched" >&2; exit 1; }

if ssh -i "$KEY" "$DEST" 'test -f /etc/vox-agent.env'; then
  ssh -i "$KEY" "$DEST" 'umask 077; cat /etc/vox-agent.env > /etc/vox-agent.env.before'      # put back when this run fails
  echo "updating: /etc/vox-agent.env on $HOST is kept${BIND:+, bind set to $BIND}${OPS:+, operations set to $OPS}"
  # Only the lines named on the command line change; every other line (the secret among them) stays. BIND and OPS were checked above.
  ssh -i "$KEY" "$DEST" "set -e; umask 077; f=/etc/vox-agent.env
    grep -q '^VOX_AGENT_SECRET=' \$f || { echo 'the engine has /etc/vox-agent.env without a secret: fix it by hand' >&2; exit 1; }
    awk -v b='$BIND' -v o='$OPS' '(b != \"\" && /^VOX_AGENT_BIND=/) || (o != \"\" && /^VOX_AGENT_OPERATIONS=/) { next } { print }
      END { if (b != \"\") print \"VOX_AGENT_BIND=\" b; if (o != \"\") print \"VOX_AGENT_OPERATIONS=\" o }' \$f > \$f.new
    cat \$f.new > \$f; rm -f \$f.new
    grep '^VOX_AGENT_OPERATIONS=' \$f || echo '(no VOX_AGENT_OPERATIONS line: this engine allows every operation)'"
else
  make_secret "$LOCAL"
  check_secret main "$LOCAL"
  { echo "VOX_AGENT_SECRET=$(cat "$LOCAL")"; echo "VOX_AGENT_BIND=${BIND:-127.0.0.1:8780}"; [ -z "$OPS" ] || echo "VOX_AGENT_OPERATIONS=$OPS"; } \
    | ssh -i "$KEY" "$DEST" 'umask 027; cat > /etc/vox-agent.env && chown root:www-data /etc/vox-agent.env'
fi
# The gateway's two lines: whatever the file held for them is dropped first, so a rerun never repeats them. The secret goes over the
# connection's input, never on a command line, and the file keeps its owner and mode (it is rewritten in place, as above). The engine then
# answers whether its operations list (the last VOX_AGENT_OPERATIONS line, as systemd reads it; none means every operation) allows `live`.
if [ "$GATEWAY" = --gateway ]; then
  live=$(gateway_line | ssh -i "$KEY" "$DEST" "set -e; umask 077; f=/etc/vox-agent.env
    IFS= read -r line
    awk '!/^VOX_AGENT_GATEWAY_(SECRET|OPERATIONS)=/' \$f > \$f.new
    printf '%s\nVOX_AGENT_GATEWAY_OPERATIONS=live\n' \"\$line\" >> \$f.new
    cat \$f.new > \$f; rm -f \$f.new
    awk '/^VOX_AGENT_OPERATIONS=/ { seen = 1; ok = 0; v = \$0; sub(/^[^=]*=/, \"\", v); n = split(v, ops, \",\")
           for (i = 1; i <= n; i++) { gsub(/^[ \t]+|[ \t]+\$/, \"\", ops[i]); if (ops[i] == \"live\") ok = 1 } }
         END { print (seen && !ok) ? \"refused\" : \"allowed\" }' \$f") \
    || { echo "$HOST: vox-gateway's lines were not written (the reason is above); the agent was not restarted" >&2; exit 1; }
  if [ "$live" = allowed ]; then
    echo "vox-gateway's agent secret set on $HOST from $GWLOCAL: it may read live only (give the same file to the gateway as agent-secret)"
  else
    echo "vox-gateway's agent secret set on $HOST from $GWLOCAL (give the same file to the gateway as agent-secret)"
    echo "warning: $HOST's VOX_AGENT_OPERATIONS leaves out live, so the agent refuses the gateway everything (404) until live is added:" \
      "agent/install.sh $DEST $KEY '' <that list>,live" >&2
  fi
elif [ "$GATEWAY" = --gateway-off ]; then
  ssh -i "$KEY" "$DEST" "set -e; umask 077; f=/etc/vox-agent.env
    awk '!/^VOX_AGENT_GATEWAY_(SECRET|OPERATIONS)=/' \$f > \$f.new
    cat \$f.new > \$f; rm -f \$f.new"
  echo "vox-gateway's agent secret removed from $HOST (the copy in $GWLOCAL is kept)"
fi
# The new version against this engine's settings, by its own Config (it names a setting it refuses, never a value), then the swap.
ssh -i "$KEY" "$DEST" "python3 -B -c '
import importlib.machinery, importlib.util, sys
loader = importlib.machinery.SourceFileLoader(\"new_agent\", sys.argv[1])
agent = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"new_agent\", loader)); sys.modules[\"new_agent\"] = agent; loader.exec_module(agent)
agent.Config(dict(l.rstrip(chr(10)).split(\"=\", 1) for l in open(sys.argv[2]) if \"=\" in l and not l.startswith(\"#\")))' /opt/vox-agent/vox_agent.py.new /etc/vox-agent.env" \
  || { ssh -i "$KEY" "$DEST" '[ ! -s /etc/vox-agent.env.before ] || { cat /etc/vox-agent.env.before > /etc/vox-agent.env; rm -f /etc/vox-agent.env.before; }'
       echo "$HOST: the new version refuses this engine's settings (above); the running agent and its settings are untouched" >&2; exit 1; }
run swap
