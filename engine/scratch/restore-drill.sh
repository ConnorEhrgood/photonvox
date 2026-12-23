#!/usr/bin/env bash
# The restore drill (BUILD-GUIDE Step 2; docs/ENGINE.md "Backup and restore"): a whole-engine backup of a scratch engine standing in for
# live-a (engine/live/backup_engine.sh, sealed to a throwaway drill certificate), moved off it, and restored onto a fresh scratch engine on an
# internal network (no way out: never a carrier) by engine/live/restore_engine.sh, with each step timed. Then: every row of every table of
# the restored engine against the source's (engine/scratch/snapshot.py; the gateways are expected to differ, switched off), the files, and
# calls placed by FreeSWITCH itself (loopback) into the restored domain.
#   engine/scratch/restore-drill.sh <source engine> <domain to call> <menu extension> <extension>
set -euo pipefail
cd "$(dirname "$0")/../.."
SRC=${1:?source engine}; DOM=${2:?domain}; MENU=${3:?menu extension}; EXT=${4:?extension}
S=engine/scratch/scratch.sh
D=/root/vox-scratch/drill
t() { date +%s.%N; }
since() { awk -v a="$1" -v b="$(t)" 'BEGIN { printf "%.1f", b - a }'; }
ssh lxc800 "rm -rf $D && mkdir -m 700 -p $D/keys && cd $D/keys && openssl req -x509 -newkey rsa:3072 -nodes -days 2 -subj /CN=photonvox-restore-drill \
  -keyout drill.key -out drill.pem > /dev/null 2>&1 && chmod 600 drill.key && docker cp drill.pem vox-scratch-$SRC:/root/drill.pem"
T0=$(t)
echo "== 1. the backup, on the source (sealed to the drill's certificate)"
$S x "$SRC" env CERT_SHA="$(ssh lxc800 "sha256sum < $D/keys/drill.pem" | cut -c1-64)" bash /dev/stdin /root/engine-backups /root/drill.pem < engine/live/backup_engine.sh | sed 's/^/   /'
backup_s=$(since "$T0"); T=$(t)
B=$($S x "$SRC" ls -1t /root/engine-backups | head -1)
ssh lxc800 "docker cp vox-scratch-$SRC:/root/engine-backups/$B $D/$B && chmod -R go-rwx $D/$B && du -sh $D/$B | cut -f1" | sed 's/^/   moved off the engine: /'
move_s=$(since "$T"); T=$(t)
echo "== 2. a fresh engine on an internal network (no way out)"
$S down drill
$S net vox-scratch-drill 172.31.63.0/24 internal
SCRATCH_NETWORK=vox-scratch-drill SCRATCH_PORTS=0 $S up drill 0 0 SCRATCH_SWITCH=0 SCRATCH_AGENT=0 | sed 's/^/   /'
echo "   its routes: $($S x drill cat /proc/net/route | awk 'NR > 1 && $2 == "00000000" { d = 1 } END { print d ? "a default route (NOT internal)" : "no default route" }')"
up_s=$(since "$T"); T=$(t)
ssh lxc800 "docker cp $D/$B vox-scratch-drill:/root/$B && docker cp $D/keys/drill.key vox-scratch-drill:/root/drill.key && docker cp $D/keys/drill.pem vox-scratch-drill:/root/drill.pem"
echo "== 3. the restore"
$S x drill bash /dev/stdin "/root/$B" --target vox-scratch-drill --key /root/drill.key --cert /root/drill.pem --start < engine/live/restore_engine.sh | sed 's/^/   /'
restore_s=$(since "$T"); T=$(t)
echo "== 4. the restored engine against the source"
for e in "$SRC" drill; do $S x "$e" python3 - save drill-check < engine/scratch/snapshot.py > /dev/null; done
$S x "$SRC" cat /root/snap/drill-check.json | $S x drill tee /root/snap/source.json > /dev/null
$S x drill python3 - diff source drill-check < engine/scratch/snapshot.py | python3 -c '
import json, sys
d = json.load(sys.stdin)
tables = {t: {k: len(v) for k, v in x.items() if v} for t, x in d["tables"].items()}
cols = sorted({c for x in d["tables"].get("v_gateways", {}).get("changed", []) for c in x["columns"]})
print("   tables that differ:", json.dumps(tables) or "none", "| v_gateways columns:", cols)
keep = ("/etc/fusionpbx", "/etc/freeswitch", "/var/lib/freeswitch/storage", "/var/lib/freeswitch/recordings", "/usr/share/freeswitch/scripts")
f = [x["path"] for k in ("added", "removed", "changed") for x in d["files"][k] if x["path"].startswith(keep)]
print("   files of the backup that differ:", len(f), f[:5])'
echo "== 5. calls into $DOM, placed by FreeSWITCH (loopback; gateways are off)"
$S x drill fs_cli -x "sofia status" | awk '$2 == "profile" { print "   profile " $1 ": " $4 }' | sort -u
echo "   the menu ($MENU): $($S x drill fs_cli -x "originate {origination_caller_id_number=$EXT,originate_timeout=10}loopback/$MENU/$DOM &park()" | cut -c1-3)"
$S x drill fs_cli -x "hupall NORMAL_CLEARING" > /dev/null
echo "   extension $EXT (not registered here: its voicemail): $($S x drill fs_cli -x "originate {origination_caller_id_number=2125550000,originate_timeout=10}loopback/$EXT/$DOM &park()" | cut -c1-3)"
$S x drill fs_cli -x "hupall NORMAL_CLEARING" > /dev/null
echo "   gateways in FreeSWITCH: $($S x drill fs_cli -x 'sofia status gateway' | awk '$1 ~ /::/ && $1 != "Profile::Gateway-Name"' | wc -l)"
echo "   a call out through the domain's own route (to its own main number): $($S x drill fs_cli -x "originate {origination_caller_id_number=$EXT,originate_timeout=10}loopback/7245550100/$DOM &park()" | cut -c1-40)"
$S x drill fs_cli -x "hupall NORMAL_CLEARING" > /dev/null
echo "== timings: backup ${backup_s} s, moved ${move_s} s, a fresh engine ${up_s} s, restore ${restore_s} s; all $(since "$T0") s"
ssh lxc800 "rm -rf $D/keys"
echo "(the drill key is removed; the sealed backup stays in $D/$B on LXC 800 until scratch.sh clean, and is useless without it)"
