Checklist for the lead (STEP5-PLAN §6), written 2026-12-12 by WP11 on branch `s5/wp11`; NOTHING in it has been run. Staging (CT 610) and LXC 800 only, never CT 600

# Step 5's staging verification: S1-S10, command by command

STEP5-PLAN §6 says what each step proves and its "done when"; this file says how, with the exact commands, what to expect, and each step's
way back. Every command runs from the runner in the merged tree (`lead`, WP1-WP11), in one shell that has run the preamble below. The
helpers it uses were written for it and tested without a host: `api/scripts/dev_s5_seed.py` (`scripts/dev-stack.sh seed-s5`; unit tests,
and API tests on LXC 800), `engine/staging/step5/` (`phones.sh`, `monitor.yml`, `calls.sql`, `records.sql`, `usage_check.py`;
`engine/tests/test_step5_staging.py`, which also runs `calls.sql` and `records.sql` on a scratch PostgreSQL), and `scripts/demo-dashboard.sh
s5` (S9). None of them has met the engine yet: where one fails, fix it and say so in the BUILD-LOG. Where a step departs from §6 it says
so: S3 (`set-monitor staging`, not `demo-sim`), S8 (written call records before the comparison) and S9 (the test organization's pane, not
the demo's).

**Before starting** (STEP5-PLAN §6):
- **Announce it.** Production's demo pane reads staging's agent (DEPLOY 2026-12-10), so S2 and S7 show there; A1's staging pieces share
  CT 610 (its gateway reads `live`; its SIPp desk phones register on `internal`).
- Profile changes by rescan, never a restart (the restart of 2026-12-11 hung). End one call with `uuid_kill <uuid>`, never `hupall`.
- `scripts/staging-check.sh` before S1, and again after S2, S3, S7 and S10 (OPERATIONS.md §5). Its guard checks must pass every time.
- **Nobody places a 911 call.** S8 writes a call record; nothing is dialed.

**Preamble** (paste once per shell):

```bash
cd ~/projects/photonvox-wt/lead
S() { ssh -i ~/.ssh/vox_staging root@10.10.0.60 "$@"; }
PSQL="cd /tmp && runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1"
DEV='cd /root/vox-dev && docker compose -f docker-compose.yml -f docker-compose.dev-lxc.yml'
DEV5="$DEV -f step5-monitor.yml"
DB="$DEV exec -T db psql -U photonvox -d photonvox -qtAX"
ORG=5e500000-0000-4000-8000-0000000000a1 SITE_A=5e500000-0000-4000-8000-0000000000b1 SITE_B=5e500000-0000-4000-8000-0000000000b2
INSTANCE=7a6b0000-0000-4000-8000-000000000001     # the dev stack's staging instance (dev_entry_seed.py), non-simulated
P=engine/staging/step5/phones.sh
mkdir -p -m 700 ~/backups/ct610
regs() {   # regs <domain>: each registration on internal: extension, User-Agent, ping status and time, seconds to expiry (never an address)
  S "fs_cli -x 'sofia xmlstatus profile internal reg'" | python3 -c '
import re, sys, xml.etree.ElementTree as ET
for r in ET.fromstring(sys.stdin.read().strip() or "<profile/>").iter("registration"):
    user, _, realm = (r.findtext("user") or "").partition("@")
    if realm == sys.argv[1]:
        m = re.search(r"EXPSECS\((\d+)\)", r.findtext("status") or "")
        print(user, repr((r.findtext("agent") or "")[:80]), r.findtext("ping-status"), r.findtext("ping-time"), m.group(1) if m else "-")' "$1"
}
mail() {   # mail [pattern]: the sink's emails, To and Subject only, oldest first (fictional addresses; the bodies stay on LXC 800)
  ssh lxc800 "cd /root/vox-test/s5-mail 2>/dev/null && for f in \$(ls -1 *.eml 2>/dev/null | sort); do echo \"\$f \$(sed -n '1p' \$f) | \$(sed -n '2p' \$f)\"; done" | grep -- "${1:-}" || true
}
problems() { ssh lxc800 "$DB -c \"select kind, subject, audience, to_char(since at time zone 'UTC', 'HH24:MI:SS'), cleared_at is not null, closed_at is not null, close_reason, words from problem where (tenant_id = '$ORG' or (tenant_id is null and instance_id = '$INSTANCE')) and opened_at > now() - interval '2 hours' order by opened_at\""; }
```

---

## S1. Read only: staging's pinging, the ping statuses, the demo's User-Agents, a channel's uuid against its call record

```bash
S "$PSQL -c \"select s.sip_profile_setting_name, s.sip_profile_setting_value, s.sip_profile_setting_enabled from v_sip_profile_settings s
     join v_sip_profiles p using (sip_profile_uuid) where p.sip_profile_name = 'internal'
     and s.sip_profile_setting_name ~ '(ping|options|register)' order by 1\""
S "fs_cli -x 'sofia status profile internal'" | grep -iE 'ping|options' || echo "(sofia prints no ping setting: the rows above are what it runs with)"
regs demo.vox.test | sort | awk '{print $2, $3}' | uniq -c        # User-Agent and ping status, counted
regs demo.vox.test | wc -l                                         # 22 (the conference room, 110, is left offline on purpose)
```
**Expected** (SPIKES §2e, as `engine/tests/conftest.py` holds staging's `internal`): `all-reg-options-ping|true|t`, `nat-options-ping|true|t`,
`apply-register-acl|providers|f`, `sip-options-respond-503-on-busy|true|t`, and **no `ping-mean-interval` row** (FreeSWITCH's own default
interval then applies). So staging probably pings registrations already, and S3 shortens the interval rather than turning pinging on. The
demo's 22 read `'PhotonVox-demo-sim'`; with the simulator's image `:1` (no OPTIONS answer) their ping status reads `Unreachable` wherever
pinging is on, with `:2` `Reachable`. Write down which. "Pinging off" is read only if S1 finds it off: nothing is switched off only to look.

**A channel's uuid against its call record** (STEP5-PLAN §5): while the simulator has a call up (it places calls through the day), list
the calls, then, two minutes after the call ended (FusionPBX imports records about once a minute), look the uuids up:
```bash
S "fs_cli -x 'show calls as json'" | python3 -c 'import json, sys
for r in json.load(sys.stdin).get("rows") or []: print(r.get("uuid"), r.get("b_uuid") or "-", r.get("direction"), r.get("created_epoch"))'
U1=<the a-leg uuid printed>; U2=<its b_uuid>
S "$PSQL -c \"select xml_cdr_uuid, coalesce(leg, 'a'), direction from v_xml_cdr where xml_cdr_uuid in ('$U1', '$U2')\""
```
**Expected:** `$U1` is a row with leg `a`. If it is, WP5's 911 match can use the channel's id (BUILD-LOG); if not, the fallback stays
(the same phone system and extension, starts within 60 s). Way back: none (reads).

## S2. The simulator that answers OPTIONS (WP3's image `:2`)

```bash
ssh lxc800 "docker ps --filter label=com.photonvox.owner=vox-demo-sim --format '{{.Names}} {{.Image}} {{.Status}}'"
```
If both containers already run `photonvox-demo-sim:2`, S2 is done: go to the checks. Otherwise (announced: the demo's phones re-register):
```bash
scripts/demo-sim.sh up          # ships sim/, builds :2, rewrites the phones' credentials file, starts both containers
```
**Checks:** the `docker ps` above shows `:2` twice; `regs demo.vox.test | wc -l` is 22; within a minute (one ping interval) every demo
registration reads `Reachable` (`regs demo.vox.test | awk '{print $3}' | sort | uniq -c`); `scripts/staging-check.sh` passes.
**Way back** (WP3 as built): the simulator as it was before WP3's merge, which builds `:1` again:
```bash
git worktree add --detach /tmp/sim-before 9468bdd^1 && (cd /tmp/sim-before && scripts/demo-sim.sh up); git worktree remove /tmp/sim-before
```

## S3. Pinging on staging's `internal` at about 15 s

**Agree first.** Pinging stays on `internal` only, never `apps` (A1's devices register on `apps`, through vox-gateway). A1's SIPp desk
phones (201, 202, 204: `phone-answer.xml`) register on `internal` and do not answer OPTIONS: they will read `Unreachable` (they stay
registered: `unregister-on-options-fail` is not set). Tell A1; its proofs dial them and never read their ping status.

What to change depends on S1:
- **`all-reg-options-ping` enabled (expected):** only the interval. Back up, add the row, clear FusionPBX's sofia cache, rescan:
```bash
S "$PSQL -c \"copy (select s.* from v_sip_profile_settings s join v_sip_profiles p using (sip_profile_uuid) where p.sip_profile_name = 'internal') to stdout with csv header\"" \
  > ~/backups/ct610/internal-profile-settings-$(date -u +%Y%m%d).csv
S "$PSQL -c \"insert into v_sip_profile_settings (sip_profile_setting_uuid, sip_profile_uuid, sip_profile_setting_name, sip_profile_setting_value,
     sip_profile_setting_enabled, sip_profile_setting_description, insert_date)
   select gen_random_uuid(), sip_profile_uuid, 'ping-mean-interval', '15', true, 'Step 5 S3: OPTIONS pings to registrations about every 15 s', now()
   from v_sip_profiles p where p.sip_profile_name = 'internal' and not exists (select 1 from v_sip_profile_settings s
     where s.sip_profile_uuid = p.sip_profile_uuid and s.sip_profile_setting_name = 'ping-mean-interval')\""
H=$(S "fs_cli -x hostname" | tr -d '\r' | head -n 1)
S "rm -f /var/cache/fusionpbx/$H.configuration.sofia.conf && fs_cli -x 'sofia profile internal rescan'"
```
- **Pinging off:** the same, plus `update v_sip_profile_settings set sip_profile_setting_enabled = true` for `all-reg-options-ping` on
  `internal` (backed up by the same `copy` first).

**Checks:** `S "fs_cli -x 'sofia status'"` lists `internal` RUNNING with its registrations; `regs demo.vox.test | wc -l` is still 22 and
every one `Reachable`; `scripts/staging-check.sh` passes. Then on the dev PhotonVox (after S5's first two steps have brought it up):
`ssh lxc800 "$DEV exec -T api python -m app.manage set-monitor staging pinging=internal"` (it prints the settings: `pinging_profiles`
`["internal"]`, `app_profiles` `["apps"]`, `required_profiles` `["internal"]`, `live_every_s` 15). **Departs from §6 S3**, which names
`demo-sim`: that instance is production's (DEPLOY.md, 2026-12-10), and the dev stack's demo was removed before the demo moved there, so
the dev stack's instance on CT 610 is `staging` (`dev_entry_seed.py`), the one S5's organization uses. Production's `demo-sim` gets the same
setting only with checkpoint A, after S10 keeps the pinging (DEPLOY.md). Whether the rescan applied the interval
shows only in S5's measured time: if S5 measures P near 30 s more than expected, the rescan did not apply it, and a profile restart needs
Connor's OK on the time (it drops every registration on `internal`, the demo's too). **Way back:**
```bash
S "$PSQL -c \"delete from v_sip_profile_settings where sip_profile_setting_name = 'ping-mean-interval' and sip_profile_uuid = (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'internal')\""
S "rm -f /var/cache/fusionpbx/$H.configuration.sofia.conf && fs_cli -x 'sofia profile internal rescan'"
ssh lxc800 "$DEV exec -T api python -m app.manage set-monitor staging pinging="
```
(and the `enabled` flag back from the CSV if it was changed).

## S4. vox-agent on CT 610: read first, probably nothing to do

GATE A1's final build left vox-agent **0.5.0** on staging (GATE-A1.md; ENGINE.md still says 0.4.0, the install before it). 0.3.0 and
later carry Step 5's facts (`operations`, `domains_limited`, `calls`; the three-way `ping`; channels' `profile`; 7 s reads), so no install
is needed if it reports 0.3.0 or later. Read it through the dev stack's API container (the secret stays sealed there, never printed):
```bash
ssh lxc800 "$DEV exec -T api python -c '
from sqlalchemy import select
from app import crypto
from app.db import SystemSession
from app.engine.agent import HttpAgent
from app.models import PbxInstance
with SystemSession() as s:
    i = s.execute(select(PbxInstance).where(PbxInstance.name == \"staging\")).scalar_one()
    st = HttpAgent(i.agent[\"url\"], crypto.unseal(i.agent_secret_sealed)).status()
print({k: st.get(k) for k in (\"agent\", \"fusionpbx\", \"operations\", \"domains_limited\", \"calls\", \"registrations\")})'"
```
**Expected:** `'agent': '0.5.0'` (or any 0.3.0 or later), `operations` listed, `domains_limited` a bool, `calls` a number. If older:
tell A1, then `agent/install.sh root@10.10.0.60 ~/.ssh/vox_staging` (keeps `/etc/vox-agent.env` whole); its way back is the
`vox_agent.py.bak-<date>` beside it and `S "systemctl restart vox-agent"`.

## S5. A test organization, its phones, a cable pull

**Set up** (once; S6-S8 reuse it). The dev stack at the merged commit (migrations 0015 and 0016 run there), the Step 5 test published,
the monitor on with every email written to files, the phones up:
```bash
scripts/dev-stack.sh up                         # ships HEAD (git archive): db, migrate (0015, 0016), api; then the API's /healthz
scripts/dev-stack.sh seed-s5                    # "state": "ready", "version": 1, every check ok (911 and 933 read, never dialed)
ssh lxc800 'mkdir -p -m 700 /root/vox-test/s5-mail && chown 10001:10001 /root/vox-test/s5-mail'
scp engine/staging/step5/monitor.yml lxc800:/root/vox-dev/step5-monitor.yml
ssh lxc800 "$DEV5 up -d monitor && sleep 60 && $DEV5 ps monitor"          # healthy (its heartbeat check: 30 s apart)
ssh lxc800 "$DEV exec -T api python -m app.manage set-monitor staging pinging=internal"   # S3's, if not done yet
$P up                                           # three containers, then "registered: 301 302 303 321 322 350"
$P wait 301 working; $P wait 350 working; $P wait 322 working; $P site "Main office" ok; $P site Annex ok
problems; mail                                  # nothing yet
```
`wait` matches the start of the state, so `working_unverified` passes `wait … working` too: if the phones read `working_unverified`, the
monitor does not take `internal` to ping (`set-monitor` above not applied yet), and S5's cable pull would wait for the registration to
expire. Fix that before going on.

The monitor reads every instance of the dev stack (the entry and A1 test organizations' too, read only); `MONITOR_ALERTS=on` with
`MAIL_SINK` writes their email to the same folder, so every count below greps the Step 5 test's own subject (`PhotonVox: Step 5 test
(dev): …`) or staff's address. Recipients: the organization's owner, `owner@s5.example.test` (it has no partner); staff:
`photon-staff@s5.example.test`. The seed sets both sites' confirm time to 1 minute and site A's per-phone alert to 5 minutes.

**The per-phone alert off first** (no email), so that the "on" run after it is not held by a re-announcement (§3.7):
```bash
ssh lxc800 "$DB -c \"update alert_setting set sites = jsonb_set(sites, '{$SITE_A,phone_offline_min}', 'null') where tenant_id = '$ORG'\""
t0=$(date +%s); $P pull a301; $P wait 301 offline $t0      # "+Ns offline (unreachable) since …": N within 60
$P site "Main office" some_offline $t0; problems            # one phone_offline (endpoint:…), no site_offline
sleep 360; mail "Step 5 test"                              # still nothing
t1=$(date +%s); $P plug a301; $P wait 301 working $t1      # within 60
sleep 330; problems                                        # the phone's problem closed (recovered), 5 minutes after it read working
```
**The per-phone alert on (5 minutes):**
```bash
ssh lxc800 "$DB -c \"update alert_setting set sites = jsonb_set(sites, '{$SITE_A,phone_offline_min}', '5') where tenant_id = '$ORG'\""
t0=$(date +%s); $P pull a301; $P wait 301 offline $t0      # N within 60: the cable pull, measured from the pause
problems                                                   # one phone_offline, no site_offline (the other three at site A are up)
sleep 330; mail "Step 5 test"                              # exactly one: "PhotonVox: Step 5 test (dev): a phone is offline", to the owner
t1=$(date +%s); $P plug a301; $P wait 301 working $t1      # back within 60
sleep 330; mail "Step 5 test"                              # exactly two: the start and "… back to normal"
```
The start email is due 5 minutes after the problem's `since` and is recorded at the monitor's next pass (every 15 s), then sent, so the
count waits 330 s, not 300 (as the recoveries do). **Done when** (§6): both pulls read offline within 60 s of the pause, measured as printed; P (the ping detection time) is that time less
the read's 15 s at most: if it is over 60 s, report P and shorten the interval (S3) or tune the debounce (§3.8). The email counts are
exact: none with the alert off, one start and one recovery with it on. Also look at the rows: `ssh lxc800 "$DB -c \"select audience,
event, status, to_address, subject from alert_mail where tenant_id = '$ORG' order by created_at\""` (sent, to the owner; staff never
for a phone). **Way back:** `$P plug a301`.

## S6. A site's uplink: both annex phones

**A 45-second pause first** (shown, never mailed; before the long one, so no recovery email holds anything):
```bash
t0=$(date +%s); $P pull b; sleep 45; $P plug b; $P site Annex ok $t0      # the outage shows (watch it in a second shell:
                                                                          # $P site Annex outage $t0), then clears
sleep 420; problems; mail "Step 5 test"                                   # its site_offline opened and closed, no new email
```
With the confirm time at 1 minute, a 45 s pause is close to it: the outage starts at the first bad read, not at the pause, and ends at
the first good read after the plug. If an email does come, compare the problem's since and its clearing with the confirm time before
calling it a failure.

**The uplink lost:**
```bash
t0=$(date +%s); $P pull b; $P site Annex outage $t0       # within 60 s
problems                    # ONE site_offline (site:…b2), "Annex lost its connection: …"; no phone_offline at the annex; Main office ok
$P site "Main office" ok                                    # site A unaffected
sleep 90; mail "Step 5 test"                                # exactly one more: "… a site's phones are offline", to the owner
t1=$(date +%s); $P plug b; $P site Annex ok $t1
sleep 330; mail "Step 5 test"                               # and one "… back to normal"
```
**Done when:** one `site_offline`, within 60 s (measured), no phone problems, site A untouched, exactly one email after the confirm time and
one recovery email; the 45 s pause shown and not mailed. **Way back:** `$P plug b`.

## S7. Blindness: the agent stopped for 4 minutes (announced)

Production's demo pane loses its `live` reads meanwhile, and A1's gateway its presence. `BLIND_AFTER_S` is 180 s from the last answer, so
3 minutes (§6's figure) is too short to see it: stop it for 4.
```bash
t0=$(date +%s); S "systemctl stop vox-agent"
$P wait 301 unknown $t0                                    # within about 60 s (STALE_AFTER_S): "unknown (blind)" or "(stale)"
ssh lxc800 "until [ \"\$($DB -c \"select state from instance_health where instance_id = '$INSTANCE'\")\" = blind ]; do sleep 5; done; date -u"
problems                                                   # monitoring_blind (instance:…), audience staff; no customer problem
sleep 30; mail "PhotonVox can't see an engine"; mail "Step 5 test"     # one staff email; no new partner email
S "systemctl start vox-agent"; t1=$(date +%s); $P wait 301 working $t1
sleep 330; mail "photon-staff"                             # and the staff recovery ("back to normal")
```
Look at the pane's words for the test organization: `ssh lxc800 "$DEV exec -T api python -c 'from app.monitor import pane; print(pane.BLIND_WORDS)'"`
is what the Dashboard shows while blind ("We can't see this phone system right now."). **Done when:** phones read unknown, one staff email,
no partner email. **Way back:** `S "systemctl start vox-agent"` (and `scripts/staging-check.sh`).

## S8. The feed, its usage figures against a direct read, and a written 911 record

**A `vox:read` token** for the test organization, made in the dev API container (the dev stack has no web app to make it from) and kept
as a header line in a 0600 file here, never printed:
```bash
(umask 077; ssh lxc800 "$DEV exec -T api python -" > ~/.config/photonvox/s5-console.header) <<'EOF'
import hashlib, secrets, uuid
from app.db import SystemSession
from app.models import IntegrationToken
from app.tokens import CONSOLE
token = CONSOLE.prefix + secrets.token_urlsafe(32)
with SystemSession() as s:
    s.add(IntegrationToken(tenant_id=uuid.UUID("5e500000-0000-4000-8000-0000000000a1"), scope=CONSOLE.scope, label="Step 5 S8 (dev)",
                           token_hash=hashlib.sha256(token.encode()).hexdigest(), hint=token[-4:]))
    s.commit()
print(f"Authorization: Bearer {token}")
EOF
feed() {   # the feed's answer into ~/s5-feed.json; prints the HTTP status
  ssh lxc800 'curl -sS -H @- -w "\n%{http_code}\n" http://10.10.0.80:8113/integrations/console/v1/phone-systems' \
    < ~/.config/photonvox/s5-console.header > ~/s5-feed.raw && tail -1 ~/s5-feed.raw && head -n -1 ~/s5-feed.raw > ~/s5-feed.json
}
feed
```
**Expected:** `200`. Validate it and map it (contract/console-feed/README.md, "Checking one answer by hand"):
```bash
(cd contract/console-feed && ~/.venvs/photonvox/bin/python -c '
import json, sys, jsonschema, check, points
body = json.load(open(sys.argv[1]))
jsonschema.Draft202012Validator(json.load(open("schema.json")), format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER).validate(body)
print(check.invariants(body) or "valid, and check.py finds nothing wrong")
for r in points.readings_for(body, {"trunk_keys": points.trunk_keys_for(body), "ext_mode": "legacy"}):
    print(r["key"], r["value"])
' ~/s5-feed.json)
```
**Expected:** valid; `sources.engine` and `sources.usage` `ok` (usage within 600 s of a read: wait up to 5 minutes after the monitor
started); the legacy keys (`ext_301_registered` … `ext_350_registered`, `registered_extension_count` 6, `enabled_extension_count`,
`total_extension_count`, `cdr_count_7d`, `concurrent_calls_peak_month`, `trunk_sip_*` for `sipp-upstream`); `phone_<id>_registered`
true for the door station 350.

**Written call records** (rows, never calls), so the usage figures compared below are not all zero (§6: "the usage figures equal a
direct read-only query"; on a domain with no records only the extension counts would be compared). `engine/staging/step5/calls.sql` writes
six rows in s5.vox.test that ended 14 to 25 minutes ago: three outbound a-legs bridged to the `sipp-upstream` trunk (two answered, 290 s and
185 s; one unanswered), an inbound call's a-leg and b-leg to the main office's number, and an internal call (302 to 303). Nothing is
dialed; no row dials an emergency number. Then wait for the monitor's next usage read (every 300 s) to follow them:
```bash
GW=$(python3 -c 'import json, sys
[p] = json.load(open(sys.argv[1]))["phoneSystems"]; print(next(t["engineGatewayId"] for t in p["trunks"] if t["id"] == "sipp-upstream"))' ~/s5-feed.json)
[[ $GW =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]] && S "$PSQL -v gw=$GW" < engine/staging/step5/calls.sql
tw=$(date -u -d '+10 seconds' +%Y-%m-%dT%H:%M:%SZ)        # a margin for the three hosts' clocks
for i in $(seq 14); do feed > /dev/null; python3 -c 'import json, sys; from datetime import datetime as d
u = json.load(open(sys.argv[1]))["sources"]["usage"]; f = lambda s: d.fromisoformat(s.replace("Z", "+00:00"))
sys.exit(0 if u["state"] == "ok" and f(u["collectedAt"]) > f(sys.argv[2]) else 1)' ~/s5-feed.json "$tw" && echo "read after the rows" && break; sleep 30; done
```
**Expected:** `read after the rows` within 7 minutes (if not, the monitor's usage read is failing: its log). If the `[[ … ]]` test is
false, the feed has no `sipp-upstream` trunk: stop and look at the instance's upstreams.

**The usage figures against a direct read** of the same domain (read only on CT 610; the held numbers as the dev PhotonVox holds them):
```bash
S "$PSQL" < engine/staging/step5/records.sql > ~/s5-records.json
ssh lxc800 "$DB -c \"select coalesce(json_agg(json_build_object('number', number, 'carrier', carrier)), '[]') from held_number where tenant_id = '$ORG'\"" > ~/s5-held.json
python3 engine/staging/step5/usage_check.py ~/s5-feed.json ~/s5-records.json ~/s5-held.json
python3 -c 'import json, sys
[p] = json.load(open(sys.argv[1]))["phoneSystems"]; print(p["totals"]); print([{k: v for k, v in t.items() if k != "engineGatewayId"} for t in p["trunks"]])' ~/s5-feed.json
```
**Expected:** `equal: N figures` (exit 0). The figures are worked out at the feed's own `sources.usage.collectedAt`, so a read after it
changes nothing. And they moved: `cdrCount7d` 6, `concurrentCallsPeakMonth` 3; `sipp-upstream`: `minutesMonth` and
`minutesMonthOutbound` 7.9, `minutesMonthInbound` 0.0, `channelsPeakMonth` 3, `minutesToday` 7.9 (unless New York's midnight fell in the
last half hour: then both sides split them the same way). Inbound minutes stay 0 on both sides: the seed holds its numbers with the
carrier `htc`, not the instance's `sipp-upstream`, so no trunk claims a call to them (`figures.on_trunk`); S8 proves the outbound, total
and peak figures and the extension counts, not inbound minutes per trunk. Run this before the 911 record below, which adds a row.

**A written 911 call record** (a row, never a call) from Ana Ruiz (301), whose end is now, so the monitor's 911 look (every 60 s, records
ended in the last 10 minutes) finds it:
```bash
S "$PSQL -c \"insert into v_xml_cdr (xml_cdr_uuid, domain_uuid, extension_uuid, leg, direction, caller_id_name, caller_id_number,
     caller_destination, destination_number, start_epoch, end_epoch, start_stamp, end_stamp, billsec, hangup_cause)
   select '5e500000-0000-4000-8000-000000000911', d.domain_uuid, e.extension_uuid, 'a', 'outbound', 'Step 5 S8 written record', '301',
     '911', '911', extract(epoch from now() - interval '40 seconds')::bigint, extract(epoch from now())::bigint,
     now() - interval '40 seconds', now(), 30, 'NORMAL_CLEARING'
   from v_domains d join v_extensions e on e.domain_uuid = d.domain_uuid and e.extension = '301' where d.domain_name = 's5.vox.test'\""
sleep 75; problems                     # emergency_call (call:5e500000-…-000000000911), "911 was called from Ana Ruiz (301) at Main office."
mail "911 was called"                  # two: the owner's ("PhotonVox: Step 5 test (dev): 911 was called") and staff's copy
```
**Done when:** the feed validates and maps, its usage figures equal the direct read with the written calls counted, the 911 record opens `emergency_call` and puts
exactly one email per audience in the sink (§6 said "one email"; WP7 copies Photon staff on every 911 call, so there are two files).
**Way back:** the rows S8 wrote (its six calls and the 911 record):
```bash
S "$PSQL -c \"delete from v_xml_cdr where xml_cdr_uuid in ('5e500000-0000-4000-8000-000000000911', '5e500000-0000-4000-8000-0000000008c1',
   '5e500000-0000-4000-8000-0000000008c2', '5e500000-0000-4000-8000-0000000008c3', '5e500000-0000-4000-8000-0000000008c4',
   '5e500000-0000-4000-8000-0000000008c5', '5e500000-0000-4000-8000-0000000008c6')\""
```
Revoke the token:
`ssh lxc800 "$DB -c \"update integration_token set revoked_at = now() where tenant_id = '$ORG' and revoked_at is null\""` and
`rm ~/.config/photonvox/s5-console.header`.

## S9. The pane at three sizes: Step 5's test organization (fictional data only, never Hickory's)

**Departs from §6 S9**, which shoots "the dev PhotonVox's demo pane": the dev stack has no demo. Its demo was removed before the demo was
seeded in production on 2026-12-10 (DEPLOY.md), and seeding it again on the dev stack would publish `demo.vox.test` to CT 610, which is
production's demo domain; `scripts/demo-dashboard.sh` alone would stop at the demo's missing phone system. So S9 shoots the Step 5 test
organization (fictional: "Step 5 test (dev)", s5.vox.test), whose pane the monitor has been filling since S5. Run it before S10 (the
phones still up, the monitor still on):
```bash
scripts/demo-dashboard.sh s5 > ~/s5-answers.json && (cd web && node scripts/dashboard-shots.mjs ~/s5-answers.json ~/s5-shots)
```
Nine shots (the whole organization, Main office and Annex, each at 1440×900, 820×1180 and 390×844); look at every one: the Phones card from
the monitor with every phone and the door station working, no site problem (S8's 911 problem listed while it is open), and no horizontal
scroll (the script prints `HORIZONTAL SCROLL` beside a shot that has one). The demo's own pane (the 22 simulated phones and the conference
room, 110, among the "extensions without a phone": decision 5 says the demo's seed marks every demo endpoint expected so that it reads
offline, but `manage demo seed` marks none; STEP5-PLAN WP11 as built) can be shot only from production's demo: a read of production,
Connor's call. Way back: none (`rm -rf ~/s5-shots ~/s5-answers.json` in S10).

## S10. Clean up, then write it down

```bash
$P down
ssh lxc800 "$DEV5 stop monitor && $DEV5 rm -f monitor && rm -f /root/vox-dev/step5-monitor.yml && rm -rf /root/vox-test/s5-mail"
ssh lxc800 "$DEV exec -T api python -m app.manage unpublish $ORG s5.vox.test"     # every row PhotonVox wrote, off the engine
ssh lxc800 "$DEV exec -T api python -m app.manage remove-domain $ORG"             # the domain and its standard rows
S "$PSQL -c \"select count(*) from v_xml_cdr where xml_cdr_uuid in ('5e500000-0000-4000-8000-000000000911',
   '5e500000-0000-4000-8000-0000000008c1', '5e500000-0000-4000-8000-0000000008c2', '5e500000-0000-4000-8000-0000000008c3',
   '5e500000-0000-4000-8000-0000000008c4', '5e500000-0000-4000-8000-0000000008c5', '5e500000-0000-4000-8000-0000000008c6')\""   # 0 (S8's way back)
rm -rf ~/s5-feed.raw ~/s5-feed.json ~/s5-records.json ~/s5-held.json ~/s5-answers.json ~/s5-shots
scripts/staging-check.sh
```
The Step 5 test organization stays in the dev stack's database, unpublished (as the A1 and entry tests stay). **Keep or revert** S3's
interval (S3's way back) and `set-monitor staging pinging=internal`; either way record in ENGINE.md what staging's `internal` pings and at
what interval, and its agent version (0.5.0). If the pinging is kept, production's `demo-sim` instance (which reads this engine) still says
"this engine doesn't ping phones" until `set-monitor demo-sim pinging=internal` is run there: that is DEPLOY.md's checkpoint A, with
Connor's go, never part of this checklist. Then the BUILD-LOG entry (§6 "done when"): each measured time, P, the email counts, S8's
`equal: N figures` (and that S8 proves the outbound, total and peak figures and the extension counts, not inbound
minutes per trunk), S9's departure (the test organization's pane, not the demo's), S1's answers (pinging, the ping statuses, the User-Agents, the uuid match), and what this proves on staging and what
stays unproven on CT 600 (its pinging, its HTC leg's channel name, agent 0.3.0 or later there: STEP5-PLAN §9 #2-#4).

## Run notes, 2026-12-12 (S1-S5 setup; the run is paused at S5)

- **S1 found pinging OFF on staging**, not on as this file expected: `internal` has no `all-reg-options-ping` row and `nat-options-ping` is
  disabled, so the "Reachable" in `sofia xmlstatus` was FreeSWITCH's default. S3's "pinging off" branch also has to INSERT
  `all-reg-options-ping` (there is no row to enable). Done with `ping-mean-interval=15`; `sofia profile internal rescan` applied both without
  a restart (OPTIONS to the demo's phones about once a second, answered).
- **S2** done (demo simulator on image `:2`, 22 registrations, all `Reachable`). **S4**: vox-agent 0.5.0, nothing to install.
- **S5's phones on the routed network cannot work** (two traps): Docker's routed mode blocks inbound traffic to unpublished ports, and
  staging treats a private address outside the local subnet as behind NAT, so FreeSWITCH pings the REGISTER's source port, not the Contact.
  `phones.sh` now puts its containers on LXC 800's own address (10.10.0.80, the demo's way) with one answer and one register port per group
  (5301-5303, 5311-5313). With that, 301, 302, 303 and 350 register, read `Reachable` and the monitor's Main office reads `ok`.
- **Open:** the two Annex phones (321, 322) register (401, then 200; `show registrations` lists them) and are pinged (`count 3`,
  `Reachable`), but then drop out of `sofia xmlstatus profile internal reg` within about 30 s, so the monitor reads the Annex offline. The
  cause is not found (the engine's log says nothing at that moment; `SQLite is BUSY` warnings appear). Not yet tried: whether it is the
  second user from one source port, or the 300 s re-register loop. **S5 onward (cable pull, uplink, blindness, feed, 911 record) has NOT
  been run.**
- **Left on CT 610 / LXC 800 as of this note:** `internal`'s two ping rows (back up: `~/backups/ct610/internal-profile-settings-*.csv`;
  way back in S3), the simulator on `:2`, the dev stack at this commit with the monitor service and `set-monitor staging pinging=internal`,
  Step 5's test organization `s5.vox.test` with six phones, baseline fingerprint `~/backups/ct610/step5-before.txt`. S10 removes them.
