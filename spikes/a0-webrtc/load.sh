#!/usr/bin/env bash
# Spike A0 (docs/SPIKES.md §2): FreeSWITCH's CPU for N concurrent browser (Opus, DTLS-SRTP) <-> G.711 calls on staging.
# Each call: a headless Chromium registered as 90xx answers FreeSWITCH's originate, which bridges it to a SIPp echo (PCMU) on LXC 800,
# so FreeSWITCH decodes and encodes Opus and G.711 both ways. FreeSWITCH's CPU is read from /proc over a window, before and during.
#   spikes/a0-webrtc/load.sh <calls> [codec on the browser leg: OPUS|PCMU] [window seconds]
# Needs: the SIPp echo on LXC 800 (vox-spike-a0-echo, 10.10.0.80:5199); ~/.config/photonvox/spike-webrtc.env.
set -euo pipefail
N=${1:?calls}; BCODEC=${2:-OPUS}; WIN=${3:-20}
here=$(cd "$(dirname "$0")" && pwd)
STG=(ssh -i ~/.ssh/vox_staging root@10.10.0.60)
export SPIKE_CHROME=${SPIKE_CHROME:-$(ls -d ~/.cache/ms-playwright/chromium-1248/chrome-linux64/chrome)}
out=$(mktemp -d)

cpu() { # FreeSWITCH's CPU in % of one core over $1 seconds (utime+stime from /proc; CLK_TCK 100)
  "${STG[@]}" "p=\$(pidof freeswitch); a=\$(awk '{print \$14+\$15}' /proc/\$p/stat); sleep $1; b=\$(awk '{print \$14+\$15}' /proc/\$p/stat); echo \$(( (b-a) * 100 / (100 * $1) ))"
}

echo "baseline (no spike calls; the demo simulator runs as usual): $(cpu "$WIN")% of one core"
for i in $(seq 1 "$N"); do
  ext=$((9000 + i))
  node "$here/call.mjs" in "$ext" $((WIN + 15)) > "$out/$ext.json" 2>&1 &
done
sleep 6
for i in $(seq 1 "$N"); do
  ext=$((9000 + i))
  "${STG[@]}" "fs_cli -x 'bgapi originate {absolute_codec_string=$BCODEC,origination_caller_id_number=4125550199}user/$ext@spike.vox.test &bridge({absolute_codec_string=PCMU}sofia/external/echo@10.10.0.80:5199)'" >/dev/null
done
sleep 4
echo "calls up: $("${STG[@]}" "fs_cli -x 'show calls count'" | grep -o '^[0-9]*')"
echo "with $N calls ($BCODEC <-> PCMU): $(cpu "$WIN")% of one core"
wait
python3 - "$out" <<'EOF'
import json, glob, sys
ok = 0
for f in sorted(glob.glob(sys.argv[1] + '/*.json')):
    try:
        d = json.loads(open(f).read()[open(f).read().index('{'):])
    except Exception as e:
        print(f, 'unreadable'); continue
    s = d.get('stats', {}); p = s.get('remotePeak', {})
    good = 'confirmed' in ' '.join(d.get('events', [])) and p.get('max', 0) > 0.01
    ok += good
    print(f.split('/')[-1], s.get('inbound', {}).get('codec'), 'lost', s.get('inbound', {}).get('packetsLost'), 'peak', round(p.get('max', 0), 3), 'ok' if good else d.get('error'))
print(f'{ok} calls with audio back from the G.711 echo')
EOF
rm -rf "$out"
