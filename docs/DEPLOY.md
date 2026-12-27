# PhotonVox in production: the first deploy

Prepared 2026-11-13 and **deployed the same evening with Connor's go-ahead** (see "Deployed" below). Hosting is decision 18 (ARCHITECTURE
§16): PhotonVox's cloud runs on the shared Photon host until there are paying customers or the host gets tight; the PBX engines stay in the
colo. GATE 1c and the write role were applied on 2026-11-13/14 and PhotonVox writes to the live engine: see "The live engine" below
(the sections after this one describe the first deploy as it was planned and done).

## Connor's runbook: everything for production, in one order (written 2026-12-12 for `main` at e69aea2; steps 0-16 RUN 2026-12-12 and 13)

**State on 2026-12-22, from our notes:** steps 0 to 16 were run on the evening of 2026-12-12 (deploy 28cf04e, the write role's scope, agent 0.5.0, one
sealed backup by hand, both changes for Hickory, the listen-in codes off). Step 18 (the nightly engine backup) is not installed. The demo's steps were
done another way on 2026-12-21, on Photon Industries. Step 32 has not been run: no Hickory phone is converted. What is on the engine now:
`docs/LIVE-A.md`. The text below is as it was written before the evening.

This is the one sequence to follow. It strings together the sections below (P1-P9, E1-E3, G1-G2, H4-H6, Step 4's steps 1-14), which
keep the long explanations. Every step names its purpose, its command, what to expect, its undo, whether it is read-only, and when:

- **[tonight]**: no customer impact; fine tonight (2026-12-12 is a Saturday).
- **[quiet hour]**: changes what Hickory's phones do, or touches both domains: a weekday evening after Hickory Church's office has
  closed. Never Saturday night or Sunday morning (services).
- **[Connor]**: only Connor can do it (an account, a number, a decision).

Every command on CT 600 goes through `py` and needs Connor's go for that command. Run from the runner, in a shell with:

```bash
VOX='cd /opt/photon/vox && docker compose -f docker-compose.yml -f docker-compose.prod.yml'
HUEPC=<Hickory Church's organization id>
```

Where a step says "run block X", the exact commands are in that block further down this file; run it as written there.
`… manage <command>` below is short for `ssh prod "$VOX exec -T api python -m app.manage <command>"`.

| # | Step | Read-only | When |
|---|---|---|---|
| 0 | Nothing left on CT 600 from the 2026-12-12 drill | yes | tonight |
| 1 | `OPS_ALERT_EMAIL` in production's `.env` | no (one line) | tonight, Connor |
| 2 | What is deployed now; a host backup; nothing publishing | yes (the backup writes a file) | tonight |
| 3 | P1: deploy `main` | no (the app only) | tonight |
| 4 | H0: HUEPC's drift | yes | tonight |
| 5 | P2: the scripts onto CT 600 | no (files in /root/photon-changes) | tonight |
| 6 | P3: the scoped role's check | yes | tonight |
| 7 | P4: a dump before the grant change | yes for FusionPBX (writes a dump) | tonight |
| 8 | P5: `gate-rw-scope` (the write role held to its own domains) | no | tonight |
| 9 | P6: vox-agent 0.4.0, operations unchanged | no (agent restart) | tonight |
| 10 | P9: one sealed engine backup by hand, to the NAS | yes for FusionPBX | tonight |
| 11 | H5 and E2's dry run: what the two HUEPC changes would do | yes | tonight |
| 12 | E1: Connor's 911 decision (made 2026-12-12: retire it, and a 9 before any number is accepted) | — | Connor |
| 13 | Change 1: E2 + E3, Emergency-911 retired, 9 accepted before any number (911, 9911 and every call entirely PhotonVox's routes), and 211, 511, 611 and 811 routed (411 stays off) | no | quiet hour |
| 14 | G1 + G2: the engine's global listen-in codes off, then the baseline | no (both domains) | quiet hour |
| 15 | H4 (or P7): vox-agent may back up | no (agent restart) | tonight or with 16 |
| 16 | Change 2: H6, the standard features without listen-in | no | quiet hour |
| 17 | Optional calls on HUEPC (never 911/933/988) | — | quiet hour, Connor with Hickory's okay |
| 18 | The nightly sealed engine backup (proposal) | no (a cron file) | tonight once approved |
| 19-30 | Step 4's demo: organization, 911 address, HTC number, GDMS, add-domain, publish, enrollment | mixed | see each |
| 31 | **Hickory fully managed, stage 1** (H1-H5): deploy the branch (migrations 0018 and 0019: stage 2's command ships with it, inert until an operator runs it), optionally the engine's one password-reading function, then the add-a-user-and-phone demo and its removal | no (the deploy; the demo adds and removes one extension) | tonight; the demo needs step 13 done |
| 32 | **Hickory fully managed, stage 2** (S1-S4): each hand-built extension's SIP password taken over: one phone the first evening, the others a day later, the main office last, the Elevator never ("The Hickory evenings, in order") | yes: that phone's password and registration | quiet hour, per extension, Connor's go each |

Steps 31 and 32 are the sections "Hickory fully managed, stage 1" and "stage 2" below (written 2026-12-13; they need step 13 first).

GATE A1a (the PhotonVox app's calling on live-a) is not in this runbook: it waits for Connor's decisions and has its own section, "Proposed
for GATE A1a", below. Nor are Step 5's checkpoints B and C (alerts by email, the PhotonConsole feed's token): "Step 5's checkpoints A, B and
C" below; checkpoint A is step 3 (with step 1 before it).

**0. (read) Nothing left on CT 600 or `py` from the 2026-12-12 drill** [tonight]. The drill's backup of live-a was streamed (`pg_dump -Fc`
and the file tar to standard output through `pct exec`; the scripts write nothing on the engine), restored on LXC 800 and then deleted
there and on the runner. This confirms it on the engine side, which no agent was allowed to read:
`ssh py 'ls -la /tmp; pct exec 600 -- bash -c "ls -la /root/photon-changes /tmp /var/tmp; ls -d /root/engine-backups /var/lib/vox-agent/backups 2>&1"'`
Expected: no file dated 2026-12-12 anywhere listed; `/root/photon-changes` holds only November's scripts, `*.pass` files and
`fusionpbx-pre-*.dump`; both `ls -d` say "No such file or directory" (0.4.0 and P9 not yet run). Undo: none.

**1. `OPS_ALERT_EMAIL` in production's `.env`** [tonight, Connor]. The deploy in step 3 starts Step 5's `monitor` service; without this
address nobody is emailed when monitoring stops (`deploy.sh` warns). Check (prints a count, never the value):
`ssh prod 'grep -c "^OPS_ALERT_EMAIL=." /opt/photon/vox/.env'` → `1` when set. To set it:
`ssh prod 'cd /opt/photon/vox && cp -p .env .env.bak-20261212 && echo "OPS_ALERT_EMAIL=<address>" >> .env'`, then the check → `1`.
Undo: `ssh prod 'cd /opt/photon/vox && cp -p .env.bak-20261212 .env'`.

**2. (read) What runs now, a host backup, nothing publishing** [tonight].
`ssh prod 'cd /opt/photon/vox && docker inspect --format "{{index .Config.Labels \"org.opencontainers.image.revision\"}}" $(docker compose -f docker-compose.yml -f docker-compose.prod.yml ps -q web)'`
→ the commit deployed now (write it down: step 3's undo). Then
`ssh prod '/opt/photon/photonboard/scripts/backup-host.sh && ls -l "$(ls -1d /opt/photon/backups/2*/ | sort | tail -1)" | grep vox'` → a new
folder holding `vox-db.dump.enc`; and `ssh prod "$VOX exec -T api python -m app.manage busy"` → `0`. Undo: none.

**3. P1: deploy `main`** [tonight]. Ships everything merged since the last deploy: A1's packages and migration 0011, Step 4's 0017 (GDMS,
phones, enrollments) and the Phones pages, Step 5 (migrations 0015 and 0016, the new `monitor` service with alerts recorded and not sent,
the pane, the PhotonConsole feed: "Step 5's checkpoints" below; this deploy is checkpoint A), add-domain (refused on live-a until step 26),
the HUEPC branch (`import-routes`, `protect-unretire`, `standard-features`, the wider drift check, the publish's emergency read and row
lock). It writes nothing on CT 600. **From this deploy until step 13, every publish of HUEPC is refused** (this includes the customer API's
publish and restore for HUEPC's admins): the new read of the engine's own dial plans finds Emergency-911 taking 911 on a transfer. It is
refused before anything is written (the version is `failed`, its error ends "refused before anything was written to the engine"; the engine,
its cache and PhotonVox's record of it are untouched), but HUEPC cannot change a greeting or a user in the meantime. So deploy this when step 13
is scheduled, or tell Hickory's admins; and nobody should publish HUEPC in between by hand. From a clean checkout beside `photon-ui` (deploy.sh needs `../photon-ui`; the main working tree had
another session's uncommitted edit on 2026-12-12):

```bash
git -C ~/projects/photonvox fetch origin
git -C ~/projects/photonvox worktree add --detach ~/projects/photonvox-deploy origin/main
cd ~/projects/photonvox-deploy && git log -1 --oneline && scripts/deploy.sh
```
Expected: the build, the migrate service's upgrades, `monitor running healthy`, `api 200`, `web 200`, board/account/console `200`, no
`OPS_ALERT_EMAIL` warning, `deployed <sha>`. Then `ssh prod "$VOX exec -T api python -m app.manage show $HUEPC"` → state `ready`.
Undo: **not a plain redeploy of the old commit.** The database is then at migrations (0015, 0016) the old code does not know, so the old
commit's `migrate` service fails and `deploy.sh` stops there (the containers running when it stops are kept). The undo is a fix forward;
if the app must go back anyway: deploy the old commit, then `ssh prod "$VOX up -d --no-deps api worker web"` to start its images without
`migrate` (not rehearsed). Never `alembic downgrade` (step 5 of Step 4's list below explains what it drops). Remove the checkout after
step 30 with `git -C ~/projects/photonvox worktree remove ~/projects/photonvox-deploy`.

**4. (read) H0: HUEPC's drift** [tonight]: `ssh prod "$VOX exec -T api python -m app.manage drift $HUEPC"`
Expected: `changed`, `missing`, `extra`, `hand_built_changed`, `standard_changed` all `[]`; `engine_listen_in` lists
`intercept-ext-polycom` (290) and `nb-conference` (345) (information only, until step 14). Anything else: a hand edit since the last
publish; stop and look. Undo: none.

**5. P2: the scripts onto CT 600** [tonight]: run block P2. Expected: the same three sha256 sums on CT 600 and on the runner. Undo: P2's.

**6. (read) P3: the scoped role's check** [tonight]: `ssh py 'pct exec 600 -- bash /root/photon-changes/gate-rw-scope.sh check huepc.pbx-pa.photoninfra.xyz'`
Expected: `photonvox_rw role: 1`, `the managed list: 0`, `tables with row security: none`, owners `fusionpbx`, `domains: 2`. Stop if any
table already has row security. Undo: none.

**7. P4: a dump before the grant change** [tonight; reads FusionPBX, writes one file]: run block P4. Expected: about 4 MB or more, the same
sha256 on CT 600 and in `~/backups/ct600/`. Undo: none (a file).

**8. P5: the write role held to its own domains** [tonight; one transaction, no restart; FusionPBX's own login is a superuser and is not
affected by row security]: `ssh py 'pct exec 600 -- bash /root/photon-changes/gate-rw-scope.sh apply huepc.pbx-pa.photoninfra.xyz'`
Expected: 31 lines `ok`, no `FAIL`. Then step 4's drift (all `[]`) and PhotonConsole's read (P5 below) → `2`.
Undo: `ssh py 'pct exec 600 -- bash /root/photon-changes/gate-rw-scope.sh undo'` → `removed: row security on 0 of the ten tables, policies 0, list 0, function 0`.

**9. P6: vox-agent 0.4.0 on CT 600, its operations unchanged** [tonight; a restart does not drop calls]: run block P6.
Expected: `active`, then `'agent'` the repository's version (`agent/vox_agent.py`'s `VERSION`: 0.4.0 at e69aea2, **0.5.0 once Step 5's
`lead` is merged**, which carries A1 P11's read-only `presence_in_domain` too), `'operations': ['cache/delete', 'check', 'live',
'status']`, `'domains_limited': True`. Undo: P6's (the `.bak-20261212` copies).

**10. P9: one sealed engine backup by hand, then to the NAS** [tonight; reads FusionPBX at low priority]: run block P9 (the suite's
backup certificate onto CT 600, `backup_engine.sh` into `/root/engine-backups`). Expected: the MANIFEST (FusionPBX 5.5.12, 2 domains, the
counts, two parts sealed in pieces (`.enc.000`, one piece for each 512 MB) with sizes and sha256; the drill's unsealed run took 4.4 s in all). Copy to the NAS:

```bash
d=$(ssh py 'pct exec 600 -- bash -c "ls -1d /root/engine-backups/engine-* | tail -1"'); n=$(basename "$d")
mkdir -p -m 700 ~/backups/ct600/"$n"
for f in $(ssh py "pct exec 600 -- ls $d"); do ssh py "pct exec 600 -- cat $d/$f" > ~/backups/ct600/"$n"/$f; done
chmod 600 ~/backups/ct600/"$n"/*; grep -i sha256 ~/backups/ct600/"$n"/MANIFEST; (cd ~/backups/ct600/"$n" && sha256sum *.enc.*)
```
Expected: the sums in MANIFEST equal the local ones. Undo: `ssh py 'pct exec 600 -- rm -r /root/engine-backups'`.

**11. (read) What the two HUEPC changes would do** [tonight].
- Change 2's dry run (H5): `ssh prod "$VOX exec -T api python -m app.manage standard-features $HUEPC"` → 22 in `add`, `"details": 178`,
  `"already_there": ["recordings"]`, **`"conflicts": []`**, 9 `excluded`, 5 `before_the_routes`. Any conflict or other counts: stop.
- Change 1's dry run (E2's first command, with the 9 and 211/511/611/811; 411 stays off): `ssh prod "$VOX exec -T api python -m app.manage protect $HUEPC 101
  --outside-prefix 9 --information on Emergency-911" > ~/vox-takeover/data/e2-dry-run.json`, then the summary command in E2 → **`new_rows` 18,
  `changed_rows` 10** (the 10 are the 911 and 9 rows; the 18 are the new `photonvox.information` dial plan and its 17 details), **59 forms: 21
  changed, 38 unchanged**, every form people dial listed before and after, 911 and 933 read from the engine's own dial plans, all 8 ok.
  Nothing is written.
Undo: none.

**12. E1: Connor's decision on HUEPC's 911** [Connor]. Decided 2026-12-12 (Connor: "go ahead", and "retire Emergency-911"; and, said directly,
"I don't want users to have to dial 9 before dialing out. If they dial a valid number, it should go out."). The hand-built Emergency-911 is
skipped on a call's first hunt (PhotonVox's `photonvox.emergency` route carries every dialed 911 today) but takes 911 and 9911 on any transfer
within the domain (`*870` redial after 911, `*67911`, a blind transfer), with HUEPC's outbound caller ID instead of the 911 one; and 9911 and
9933 (9 is the outside-line digit people at Hickory dial from habit) reach no dial plan today: the phone gets 480. So: retire Emergency-911,
and set the site's outside-line digit to 9, which the compiler writes as an **optional** 9 in front of every outbound route (never required:
a number dialed without it routes exactly as before; docs/ENGINE.md, "HUEPC: 911 with a 9", proves it form by form). **And, Connor 2026-12-12
("go ahead and add the N11 numbers. No need for 7 digit dialing"): 211, 511, 611 and 811 routed, with or without that 9; and, Connor 2026-12-13
("split 411 onto its own switch, off for now"), 411 is NOT routed for Hickory** (docs/ENGINE.md, "HUEPC: the N11 numbers"; ARCHITECTURE decision
34): 411 is usually charged per call by the carrier, which nothing here can count or cap, so it has a switch of its own and stays off until
Connor turns it on (block E5, and the 411 caveat below E4). One change, one publish.

**13. Change 1: Emergency-911 retired, 9 accepted, and 211, 511, 611 and 811 routed (411 off), so 911 is PhotonVox's managed route only, 9911
reaches it, and 211, 511, 611 and 811 go out** [quiet hour]. Run block E2 (dry run, then `protect-apply`), then block E3 (the publish with HUEPC's
checksums before and after).
**How to confirm the publish wrote nothing else:** step 11's dry run lists exactly 10 rows changed and 18 new (changed: Emergency-911's
`dialplan_enabled`; the five PhotonVox routes' XML: block, emergency, national, service, toll_free; and the pattern of the four that have one,
as a dial plan detail; new: the `photonvox.information` dial plan and its 17 details; no extension, number, menu, voicemail or ring group row),
named one by one; E3's `diff` of the two checksum files shows **one line pair for `v_dialplans` and one for `v_dialplan_details`**, and
`v_extensions`, `v_voicemails`, `v_destinations`, the menu tables and the ring group tables **identical**; the publish reports `"state": "ready"`
and its checks all `"ok": true`, among them 911, 933, 9911 and 9933 read twice (`emergency, read`: from the plan; `emergency, live read`: from
the engine's own dial plans, from every extension, on a first hunt and on a transfer), never dialed; drift all `[]`. If production's document
differs from the one proved (an international country allowed, say), the dry run says so: more routes in the 10 changed rows (and the information route's rows are the same either way). (If Connor chose "leave
it", there is no publish; step 4's drift is the check.)
Undo: block E3's undo (`protect-unretire`, the version before published again, one command on CT 600); drift `hand_built_changed` `[]` again.
**Until this step is done, a publish of HUEPC is refused** (the live read finds Emergency-911 taking 911 on a transfer), before anything is
written: nothing is put back because nothing was changed. **The undo is not a full return to the state before step 3**: it switches
Emergency-911 on again, and the refusal applies again, so a publish of HUEPC (and step 16) waits for step 13 to be done again.

**14. G1 + G2: the engine's global listen-in codes off** [quiet hour; both domains]. `*97<ext>` (intercept another extension's call, no
PIN) and `*30<n>` (join conference n) are global dial plans reaching every domain, so HUEPC's features are not "without listen-in" until
they are off. Run block G1 (its read first: both enabled, orders 290 and 345), then
`ssh prod "$VOX exec -T api python -m app.manage watch-outside $HUEPC"` (G2). Expected: the two names and ids, the cleared cache files;
drift `engine_listen_in` `[]`; `*97` alone still reaches voicemail. Undo: G1's (the same `update` with `true`, the same cache clear).

**15. H4: vox-agent may back up** [tonight, or just before step 16; an agent restart]: run block H4 (`backup` added only). If Step 4's demo
follows soon, run block P7 instead (step 26): it adds `backup`, `domain/add` and `domain/remove` in one go. Expected: `active`, the
operations line. Undo: H4's (the `.bak-features-20261212` copy).

**16. Change 2: the standard features without listen-in** [quiet hour; HUEPC's feature codes change; after step 13: with Emergency-911 still on,
speed dial `*0` is one more transfer path into it, and every later publish of HUEPC is refused]:
`ssh prod "$VOX exec -T api python -m app.manage add-standard-features $HUEPC"; echo "exit $?"`
Expected: `exit 0`, `"outcome": "added"`, a backup (`<stamp>-pre-features-huepc…dump`, about 4.3 MB), `written` 22 dial plans and 178
details, `cache cleared`, `"changed_elsewhere": []`; then drift all `[]` (`standard_changed` included). Exit 1 (`refused`/`undone`): nothing
stays on the engine; exit 3 (`stuck`): run the undo. Run again: `"already added"`.
Undo: `ssh prod "$VOX exec -T api python -m app.manage remove-standard-features $HUEPC"` → `"outcome": "removed"`, 22 removed; drift `[]`.

**17. Optional calls on HUEPC** [quiet hour, Connor, with Hickory's okay; **never 911, 933 or 988**]: one desk phone to another; `*97`
(voicemail); a call parked on `*5900` and picked up with the announced slot (`*5901`) from another phone. Undo: none.

**18. The nightly sealed engine backup (proposal; not run anywhere)** [tonight once approved; needs steps 5 and 10]. Today live-a has no
backup of its own beyond the dumps taken by hand. Proposed: `engine/live/vox-engine-backup.cron` on CT 600 (03:45 every night, P9's
command at low priority, sealed to the suite's certificate, 7 nights kept in `/root/engine-backups`), and step 10's copy to the NAS run
each morning from the runner.

```bash
ssh py 'pct exec 600 -- systemctl is-active cron'                       # read: cron runs on CT 600 (expected: active)
scp engine/live/vox-engine-backup.cron py:/tmp/
ssh py 'pct push 600 /tmp/vox-engine-backup.cron /etc/cron.d/vox-engine-backup --perms 0644 && rm /tmp/vox-engine-backup.cron && pct exec 600 -- cat /etc/cron.d/vox-engine-backup'
```
Expected: `active`, then the file. The next morning: a new `engine-fusionpbx-<stamp>` folder (two parts in `.enc.NNN` pieces and MANIFEST) and
`/var/log/vox-engine-backup.log`. Undo: `ssh py 'pct exec 600 -- rm /etc/cron.d/vox-engine-backup'`. Open: nothing alerts when a night's
backup fails (the morning copy finds no new folder); the copy to the NAS is by hand until it has a scheduler (OPERATIONS O1).

**Step 4's demo** (a real Photon organization beside HUEPC on live-a, a real HTC number, a GRP2602G enrolled by scanning). The detail is
in "Step 4's demo on the live engine" below; these are its steps in this runbook's order. None changes HUEPC (each ends with its drift,
0). They can run on any evening once Connor's items (19-22) are done.

- **19. [Connor] The organization:** in the directory, Photon's own (or a demo) organization with **vox** on and a site at the address
  where the demo phone will sit (its 911 address). Undo: switch vox off.
- **20. [Connor or agent] The 911 address:** Platform → 911, or `ssh prod "$VOX exec -T api python -m app.manage set-911 <org> <site id>
  <key> <street> <city> <state> <zip> <note>"`. Expected: validated. Undo: none needed (a record).
- **21. [Connor] The HTC number:** routed by HTC to live-a's trunk like HUEPC's, its 911 address registered with HTC; staff assign it to
  the organization (`PUT /platform/numbers/<number>`). Undo: unassign; HTC releases it.
- **22. [Connor] GDMS:** organization "PhotonVox" (196883), root site "Photon" (836355); the go for the first GDMS writes.
- **23. GDMS connected** [tonight]: `{ cat ~/keys/gdms.env; echo GDMS_ORG_ID=196883; echo GDMS_ROOT_SITE_ID=836355; } | ssh prod "$VOX exec -T api python -m app.manage gdms set"`
  (standard input, never a command line), then `… manage gdms check` (read). Expected: names and lengths only, the check ok. Undo: `gdms off`.
- **24. HUEPC's phones adopted** [tonight; read-only toward GDMS]: `… manage gdms adopt $HUEPC 836356 <its site id>`. Expected: each phone
  and its extension. Undo: none needed (records only).
- **25. How phones reach live-a** [tonight]: `… manage set-sip-access live-a transport=udp port=5060 outbound_proxy=<the public name or
  address HUEPC's phones use>`. Undo: `set-sip-access live-a outbound_proxy=`.
- **26. P7: live-a allows adding domains** [tonight; an agent restart]: run block P7. Expected: the operations line with `backup`,
  `domain/add`, `domain/remove`; `ReadWritePaths` and `StateDirectory` as P7 says. Undo: P7's.
- **27. The phone system created in PhotonVox** [tonight; nothing on the engine]: Phone system → Start as the organization's owner;
  `… manage show <org>` prints its domain (`<6 characters>.sip.photoninfra.xyz`). Undo: none needed.
- **28. P8: the domain added** [tonight; HUEPC unchanged, proved by the command itself]: `… manage add-domain <org>`. Expected:
  `"outcome": "created"`, a backup, written 23 dial plans and 186 details, agent told, `"changed_elsewhere": []`; then
  `… manage drift $HUEPC` all `[]`. Undo: `… manage remove-domain <org>`.
- **29. Build and publish the demo phone system** [tonight]: in the app (one user, the number ringing them, the site's 911). Expected:
  `ready`, its checks ok (911 and 933 read, never dialed); HUEPC's drift `[]`; one internal call on HUEPC (101 → 100). Undo:
  `… manage unpublish <org> <domain>`, then step 28's undo.
- **30. [Connor] The enrollment test:** Add phones → scan the GRP2602G → user → Add; plug it in; the card goes Added → Online →
  Registered; call the number; call out. Undo: Remove on the card (deletes the device in GDMS). Optional afterwards: GDMS's push
  (`… manage gdms push https://api.vox.photonind.com`, Connor's go; undo: `gdms push` again or remove the subscription in GDMS).

## Holding an organization's changes (`PUBLISH_HOLD`; December audit, 2026-12-23)

For a release whose next publish changes something on an engine that has to wait for a planned evening. A deploy never writes to an engine, but
**any publish after it takes the release's change along**, a customer's small edit too. `PUBLISH_HOLD` in the host's `.env` lists the organizations (ids,
separated by commas) nobody publishes for until then. It is a setting, so it stands before the version that reads it starts:

```bash
HUEPC=1fe5a7d9-9b71-493c-a0a9-4ce5616a07ba        # in the same shell: with the name unset the line would hold nobody
ssh prod "cd /opt/photon/vox && cp -p .env .env.bak-\$(date +%Y%m%d) && printf '\nPUBLISH_HOLD=%s\n' '$HUEPC' >> .env && grep -cE '^PUBLISH_HOLD=[0-9a-f-]{36}\$' .env"   # 1
```

`scripts/deploy.sh` then asks the new build who is held, prints it, and stops when an entry is not an organization's id or has no phone system, or the line is
there and holds nobody. With no line at all it only says "nobody's" and goes on. A version
before this release does not know the setting: going back to it ends the hold (and that version publishes its own, old route). Any time later:
`ssh prod "$VOX exec -T api python -m app.manage publish-hold"`.

**While it stands**
- The customer's pages say: "Photon is preparing maintenance on this phone system. Your changes are saved and go live after it. ... If a change can't wait (a
  wrong 911 address, for example), contact Photon." Edits are saved into the draft; Publish and going back to a version are off; adding a user together
  with a phone, or removing a phone together with its user, is refused in words.
- Staff get "a change did not go through" once a change waits (with `MONITOR_ALERTS` `staff` or `on`; else it is only on the staff page).
- A version that was queued before the deploy is not published. It reads "Failed: not published: Photon is preparing maintenance ..."; its change is in
  the draft.
- The operator's commands that write to that engine for the organization are refused: `publish`, `republish`, `unpublish`, `reset-phone-system`, `add-domain`,
  `remove-domain`, `add-standard-features`, `remove-standard-features`, `gdms manage-phones --apply`. Dry runs, `drift` and `protect-apply` (it only marks the
  next publish) work.
- **Not held, on purpose:** a removed phone's password still stops working at once (one extension's password on the engine, nothing else); an app device's
  sign-out; `gdms manage-phones --undo`; putting back a version after a publish that was let through and failed; reads, the monitor and 911 email. A phone for
  somebody who is on the phones can be added (GDMS only).

**The evening:** the dry run (`manage protect $HUEPC 101`), and read what waits in the draft too: it goes along. Then let that one command through, the hold
still standing for everybody else: `ssh prod "$VOX exec -T -e PUBLISH_HOLD= api python -m app.manage publish $HUEPC '<note>'"` → `"state": "ready"`, and `manage drift`.

**An undo does not bring the release's change back out,** and neither does a publish that failed: this version builds every version of the phone system its own
way. After a failure `version <n> restored` means the office's changes are off the phones and the release's change is **on** them. "putting the previous version
back failed too" means that the worker tries it again by itself for a day (the hold does not stop that), with the release's change and without test calls: do not
leave it at that, run the next command.

**The way back for the engine** is the version from before, for one command; the release and the hold stay as they are (rehearsed 2026-12-23 with both versions'
code: every row as it was). It needs the images kept under a name of their own on the day of the deploy, because `previous` moves on with the next one:

```bash
# before the deploy, once:
ssh prod 'for s in api web; do docker tag $(docker inspect -f "{{.Image}}" photonvox-$s-1) photonvox-$s:before-911; done; docker images | grep before-911'
# the way back on the evening: the draft again, with the change of the release out of it
ssh prod "cd /opt/photon/vox && IMAGE_TAG=before-911 docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm --no-deps -T worker \
  python -m app.manage publish $HUEPC 'the 911 route as before' < /dev/null"        # "ready"
```

`republish $HUEPC <version>` in its place also takes the office's changes off the phones **and out of the draft**: what they saved has to be entered again.
`manage drift $HUEPC` then reads as before the evening (`changed` and `missing` empty, the release's rows `waiting`).

**When all is well, end the hold the same evening:** `ssh prod "sed -i '/^PUBLISH_HOLD=/d' /opt/photon/vox/.env && $VOX up -d --no-build --no-deps api worker monitor"`,
then look at the Overview: what somebody saved after the publish is still in the draft, and nobody sends it by itself. The pages promised that it goes live after the
maintenance, so publish it. Remove the `before-911` images some weeks later.

## The December audit's release (written 2026-12-23, for the merge on branch `audit/vox`; NOTHING in it has been run)

API, worker, monitor and web app together, with **migration 0027** (`phone_system.put_back`, the problem kind `change_stuck`, a read right on
`alembic_version`) and **migration 0028** (what a phone tells about itself: the table `app_device_event`, four columns on `app_device`, the problem
kind `app_dialer_failed`), **0029** (`app_device_event.line_ended_at`), **0030** (`integration_token.expires_at` and `staff_told`) and **0031** (the problem
kinds `emergency_read_differs` and `carrier_balance_low`). All only add: the version before runs beside them and after them. `scripts/deploy.sh` as always: it migrates first. The
gateway and the phone app may come before or after, in any order: each works without the others' new parts.

**Before** (reads only):
1. The settings the new behavior depends on, set or not (never their value): `for k in MONITOR_ALERTS OPS_ALERT_EMAIL HTC_E911_EMAIL; do ssh prod
   "grep -c '^$k=.' /opt/photon/vox/.env"; done`. `OPS_ALERT_EMAIL` should be set: staff are now emailed when the directory copy stops, whatever
   `MONITOR_ALERTS` is, and customers read "contact Photon" instead of "Photon has been told" while alerts are off or no address is set.
2. If `MONITOR_ALERTS` is `staff`: from this release on, 911 email also goes to the extra addresses an organization has set (Settings, Alerts). Look
   which have one. With `off` nothing new is sent to any customer.
   And `HTC_E911_EMAIL`: empty, no 911 address change reaches HTC, as before; from now on the worker's log and the staff summary say so.
3. Hickory's state: `ssh prod "$VOX exec -T api python -m app.manage drift $HUEPC"` (empty lists), and its Overview shows nothing waiting to be published.
   **Then hold it: `PUBLISH_HOLD=$HUEPC` in `.env`** (the section above). Without it the first edit of any user there publishes the new 911 route, at any hour.
   **And keep today's images as `before-911`** (the same section): the way back on Hickory's evening needs them, however many deploys come in between.

4. **New settings, all with a safe default: nothing has to be set.** `RETENTION_*` (nothing is deleted; OPERATIONS.md §12), `LIVE_911_CHECK=report` (§13),
   `CARRIER_LOW_BALANCE=15` (TELNYX.md, "The balance").

**After the deploy:**
5. `curl -s https://api.vox.photonind.com/readyz` → `"ok": true`, `"schema"` = `"expected"`, `try_age_s` under 300 five minutes later. The worker's log
   has no `ending the worker`; its container is healthy.
6. A dashboard still shows the call history and voicemail: it now reads an engine through the monitor's login and short limits. If the voicemail card
   says it cannot be read, that login lacks the right on `v_voicemail_messages`.
7. **`manage drift` lists `waiting` rows for every phone system: one dial plan, `photonvox.emergency`, and its details.** That is this release, not a hand
   edit, so the pages keep saying that all is well: the route now also takes 911 and 933 behind an 8 or a 9 and never hides the number (docs/ENGINE.md,
   "911 at every site"). 911 keeps working as it did until the next publish; leaving a system like that for weeks does no harm. Check that `changed` and
   `missing` are empty and nothing but that dial plan waits, then publish each phone system again.
   **Any publish brings it, also a customer's own:** an admin who edits one user sends the whole phone system, this route with it, and so does a failed
   publish when the version before is put back. It is checked there as always (911 is read before and after, and a failure puts the version before back).
   So Hickory's changes are held until its evening (step 3).

8. **Only platform administrators order numbers, give them back to Telnyx or remove a 911 registration now** (the directory's flag, not every member of partner
   Photon). Platform, Number stock shows Connor the buttons; whoever should have them too gets the flag in PhotonID.
9. `manage check-911` (reads only): every phone system PhotonVox built with `differs` empty. A phone system that still runs the version before may list 8911, 8933,
   9911 and 9933 until it is published again (its route takes them only from this release on): no email comes of that, because the read tells staff only
   after a publish of this release, or after `check-911` found something and kept it. So run it for one phone system at a time, after its publish.
10. Platform, Records: `911 calls` and the email figures, deletion Off everywhere. Settings, PhotonConsole and PhotonEntry connection: a token made before has
   "No end date"; make a new one in its place when convenient.

**Hickory, in a quiet hour, with Connor's go** (the hold standing: the publish below needs `-e PUBLISH_HOLD=`, the section above)**:** first the dry run, `ssh prod "$VOX exec -T api python -m app.manage protect $HUEPC 101"`: `would_write`
names only `photonvox.emergency` and its details (1 dial plan and 10 of its details changed, 4 details new, on the Hickory-shaped fixture), `forms` changes only
8 + 911 and 8 + 933 (and 9 + 911, 9 + 933 if its site had no prefix), and all 12 results of `emergency` are ok. Anything else: stop and read it. Then, if the
Overview shows nothing else waiting (or what waits may go along), `manage publish $HUEPC "911 behind an 8 or a 9; the number never hidden"` → `ready`, every check ok, 911 read
twelve times. Then `manage drift $HUEPC`: empty again, nothing `waiting`. Nothing is dialed. A call from Hickory to `*67` and an ordinary number still hides the number.

**What the office at Hickory sees from the deploy on:** on the Overview the maintenance sentence, and a yellow note that PhotonVox doesn't check their numbers' 911
addresses with the carrier (true before too; new is that it is said). Tell them before they ask.

**While the new version starts, the pages and the API are away** (the old containers are replaced before the migrations run). If a migration fails they stay away until
the way back that `deploy.sh` prints is run. Calls, 911 and voicemail do not need them.

**The way back:** the images before, without `migrate` (step 3 of the runbook above: the migrations stay, the version before runs with them). One
thing first: the monitor before has no words for the four new kinds of problem. So stop this release's monitor and worker, delete those problems, then
start the images before: `ssh prod "$VOX stop monitor worker"`, `ssh prod "$VOX exec -T db psql -U photonvox -d photonvox -c \"delete from problem where
kind in ('change_stuck', 'app_dialer_failed', 'emergency_read_differs', 'carrier_balance_low')\""`. **Never `alembic downgrade`:** below 0028 it would drop `app_device_event`, which holds each person's kept
confirmation of the 911 notice (it refuses while the table holds anything). A phone system
published by this release reads "changed" under the version before, again for `photonvox.emergency` alone, until it is published once more.

## The second way out for 911 (written 2026-12-23, branch `feature/911-backup`; NOTHING in it has been run)

What it is: docs/911-SECOND-WAY-OUT.md, part 2. It does nothing until staff set it for a site, so the deploy changes no phone system.

**With it:** API, worker, monitor and web app together; **migration 0032** (one more word in the rule for kinds of problems; it only widens). One setting with a default:
`EMERGENCY_BACKUP_AFTER_S=6` (3 to 20). Nothing on the engine, nothing in the gateway or the phone app. It comes after the December audit's release (0027 to 0031), or with it.

**After the deploy:** `readyz` says schema 0032. `manage drift` for every phone system shows what it showed before (this release writes the same rows for a system without a second way). Platform, 911 lists every
site with "One way out" and what stops a second one.

**Order for the first site:** the staging plan, then the evening at Hickory, both in 911-SECOND-WAY-OUT.md. Each step there needs Connor's go; ordering the numbers costs money.

**The way back.** As long as no phone system has a second way, as always: the images before, without `migrate`. **Once one has: take every second way out first** (Platform, 911, "Take the second way out away", then publish).
The version before does not know the setting: it can't read such a document, so that organization's pages, publishes and checks fail there (its phones and its 911, both ways, go on working: the engine does not need PhotonVox for a call).
That is true of **any version kept before 0032, Hickory's `before-911` images too**: put them away once the second way is set. Kept old versions of the document may still name it; a restore of one gives nobody a second way back. Then stop the
monitor and the worker, delete the new kind of problem (`delete from problem where kind = 'emergency_second_way'`), and start the images before. Never `alembic downgrade`.

**If this version can't publish any more** and must go: stop the API, the worker and the monitor, then take the setting out of what is stored, so the version before can read it again. The engine keeps both
ways out until that version publishes, which takes the extra route away; its drift check shows the route as changed until then.
```sql
update phone_system set draft = draft
  || jsonb_build_object('sites', (select coalesce(jsonb_object_agg(k, x - 'emergency_backup'), '{}') from jsonb_each(coalesce(draft -> 'sites', '{}')) e (k, x)),
                        'users', (select coalesce(jsonb_object_agg(k, x - 'emergency_backup'), '{}') from jsonb_each(coalesce(draft -> 'users', '{}')) e (k, x)))
  where draft::text like '%"emergency_backup"%';
update phone_system_version set document = document
  || jsonb_build_object('sites', (select coalesce(jsonb_object_agg(k, x - 'emergency_backup'), '{}') from jsonb_each(coalesce(document -> 'sites', '{}')) e (k, x)),
                        'users', (select coalesce(jsonb_object_agg(k, x - 'emergency_backup'), '{}') from jsonb_each(coalesce(document -> 'users', '{}')) e (k, x)))
  where document::text like '%"emergency_backup"%';
delete from problem where kind = 'emergency_second_way';
```

## Moving numbers in from another provider (written 2026-12-27, branch `feature/porting`; NOTHING in it has been run)

What it is: docs/PORTING.md. Off by default, and nothing writes a transfer while it is off, so the deploy changes no phone system and sends Telnyx nothing.

**With it:** API, worker, monitor and web app together; **migration 0035** (four new tables; `held_number.state` and `problem.kind` each allow more words; nothing for the API's role). It only adds: the version before runs beside it and
after it. One setting: `NUMBER_TRANSFERS=false` (the default). It follows 0034.

**The proxy, before it is switched on:** a signed letter can be 5 MB, and PhotonVox's Caddy file lets 2 MB through. `deploy/caddy/vox.caddy` now allows 6 MB on `/platform/transfers/*/papers/*` alone, and keeps these requests out of the
proxy's access log: a paper's address has its file's name in it, often with the customer's. (Both tried with Caddy 2.11.7, the version on the host, and its log settings.) It is copied into place by hand, as at
the first deploy (step 5 there: `scp`, `caddy validate`, `caddy reload`; never recreate the proxy; Connor's go). Without it, larger scans fail in the browser with no sentence of ours, and the names of letters and bills are in the proxy's log.

**After the deploy, still off:** `readyz` says schema 0035. `manage drift` for every phone system shows what it showed before. Platform has no Transfers.

**Switching it on** (Connor's go): what to ask Telnyx first is at the end of PORTING.md. `carrier-show` must show the connection, and `OPS_ALERT_EMAIL` be set: its three alerts go there. `NUMBER_TRANSFERS=true` in the host's `.env`, then
recreate `api`, `worker` and `monitor` (`docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --no-deps api worker monitor`). Then the one real number of PORTING.md, "Trying it", with Connor's yes for it: a draft costs nothing;
sending it asks the old provider for the number.

**Switching it off again** (`NUMBER_TRANSFERS=false`, the same three recreated) takes the pages away and starts nothing new. **What is under way goes on**: the worker reads it, the numbers arrive, staff are told. To stop one, cancel it on the page first.

**The way back:** the images before, without `migrate`, as always; the three kinds of problem go first, since the monitor before has no words for them: `ssh prod "$VOX stop monitor worker"`, then `delete from problem where kind in ('port_attention',
'port_not_ready', 'port_late')`. Tried with 059aff2 on schema 0035, with numbers in `porting` and open transfers (2026-12-27): it publishes them as incoming numbers, refuses them as a caller ID, a direct number that is shown, a site's 911
number and 911's second way out, and its worker, monitor and pages leave them as they are. **But it doesn't know of transfers:** nobody reads them, a number that moves meanwhile rings and stays `porting`, no alert says that one is late, and
Number stock would let staff give one to another organization. So go forward again before the day of a transfer that is under way; what moved is then taken over by the next pass.
**Never `alembic downgrade`:** it drops the signed letters, which must be kept for two years (it refuses while a number is on its way).

## Starting over: an organization back to "no phone system" (`manage reset-phone-system`; for a customer demo on live-a)

For a real organization whose phone system PhotonVox built (never Hickory's, which is taken over in place; never the demo, which has `demo remove`) and
that must start from the Start button again. Run on the production API container as the other `manage` commands; each step is safe to run again.

1. Its phones removed first, in the app (Remove on each card). The command refuses while any phone is still added or being added or removed, and
   while a version is being published.
2. `… manage unpublish <org> <domain>` then `… manage remove-domain <org>`: the phone system's rows and then its (now empty) domain off the engine.
   Skip both and the domain stays on the engine, empty and harmless; `remove-domain` needs the phone system, so it cannot be run after step 3.
3. `… manage reset-phone-system <org> <domain>` (the domain typed again). It takes the phone system off its engine as `unpublish` does (a no-op after
   step 2), the domain off the gateway when the engine has one (the reset stops, changing nothing, if the gateway cannot be told), and then removes the
   phone system from PhotonVox: versions, document, engine rows and passwords, app links, devices, pairing codes, gateway record, monitor readings, and
   finished phone rows. It prints what went and what it kept, and audits `phone_system.reset`.
4. The organization sees no phone system and the Start button. A new Start picks a new random domain; the first publish adds it to the engine.

Kept, so nothing that costs money or took a person's time is redone: the organization and its sites, each site's validated 911 address, every number it
holds (Telnyx's with their 911 registration), its carrier override (Telnyx's routes; no `set-routing` again), Photon's carrier connection, and the
911 rows and requests of an email carrier (HTC: what that carrier has on file). Cleared: Telnyx's per-number 911 mirror rows (the next publish makes
them again from the number's registration). Not touched: GDMS (a SIP server made there for the old domain stays; the reset makes no GDMS call). Undo:
none for the phone system itself (the document is gone with it); `audit_log` keeps the record.

## Step 5's checkpoints A, B and C (written 2026-12-12 by STEP5-PLAN WP11; A went out with the deploy of 2026-12-12; B and C are not in our notes). Connor's go for each

Step 5 (the monitoring pane, alerts, the PhotonConsole feed) is merged on `lead` and ships with the next deploy of `main`. Its three
checkpoints (STEP5-PLAN §4 and §9 #1) are therefore one deploy and two later switches. The runbook's shell (`VOX`, `HUEPC`) applies, plus
`DB() { ssh prod "$VOX exec -T db psql -U photonvox -d photonvox -tAc \"$1\""; }` for the reads below.

**What the next production deploy changes (Step 5's part):**
- **Migrations 0015 and 0016** (expand only: new tables, and new columns with defaults). The chain is 0010 → 0011 (A1) → 0017 (Step 4) →
  0015 → 0016. Never `alembic downgrade` to undo a step (the runbook's step 3).
- **A new service, `monitor`** (the API's image, `python -m app.monitor`; 128 MB ceiling in `docker-compose.prod.yml`, about 60 MB used;
  `deploy.sh` waits up to two minutes for it to be healthy, and fails otherwise). It reads every active engine: live-a (CT 600) through
  vox-agent (`status` every 30 s, `live` for HUEPC's domain every 15 s: both already allowed there) and its database as `photonvox_rw` (one
  connection at most, read only, cut at 15 s; 911 records every 60 s, usage figures every 300 s), and the demo's engine (CT 610) the same
  way. **Nothing is written to any engine** and no agent operation is added.
- **Settings:** `OPS_ALERT_EMAIL` (set before the deploy: the runbook's step 1; without it `deploy.sh` warns and staff are told nothing),
  `MONITOR_ALERTS` **default `off`**: every alert email is recorded in `alert_mail` as not sent, with its words, and none goes out. Defaults
  that need no line: `ALERT_MAIL_STREAM=outbound`, `ALERT_PHONE_OR_SITE=false`, `WEB_URL=https://vox.photonind.com`. `MAIL_SINK` must stay
  unset (production refuses it).
- **What people see:** the Dashboard's Phones card and problems from the monitor (Hickory's reads "7 of 7 phones online · 3 extensions
  without a phone" unless those users have phones: STEP5-PLAN §9 #8; and "this engine doesn't ping phones…" until live-a's pinging is
  recorded: §9 #2-#3), the trunk card's "Photon is checking." (alerts off), the Customers list, Platform → Organizations and Instances
  (each engine's health, gateways and stock, the monitor's health, failed alert emails, maintenance windows), the Phones page's extensions
  and an extension's page (Check now reads vox-agent's `live` once), Settings → Alerts and Settings → PhotonConsole connection.

**Checkpoint A: the monitor and the pane** (the runbook's step 3, with step 1 before it). After the deploy, read only:
```bash
ssh prod "$VOX ps --format '{{.Service}} {{.State}} {{.Health}}' monitor worker"     # monitor running healthy; worker running healthy
DB "select now() - last_cycle_at, host from monitor_state"                         # under 30 s
DB "select i.name, h.state, h.agent_version, h.registrations, now() - h.collected_at from instance_health h join pbx_instance i on i.id = h.instance_id"
DB "select status, count(*) from alert_mail group by 1"                            # only skipped, or no rows
ssh prod "$VOX exec -T api python -m app.manage set-monitor live-a"                # shows the defaults: no pinging, no trunk profiles
ssh prod "$VOX exec -T api python -m app.manage drift $HUEPC"                      # all [] (the monitor writes nothing to the engine)
```
Expected: live-a `ok` with its agent's version and about 7 registrations, read within a minute; the demo's engine `ok`. Then look at
Hickory's Dashboard (Connor, or staff, audited). **Settings that wait for Connor's answers:** `manage set-monitor live-a pinging=internal`
only once CT 600 is known to ping (§9 #2, #3); `manage set-monitor live-a trunk=htc:htc` once vox-agent 0.3.0 or later runs there (the
runbook's step 9, P6); `manage set-monitor-db live-a` with `photonvox_ro` optionally (§9 #5). **The demo's engine** (`demo-sim`, CT 610,
simulated: never mailed): it reads "this engine doesn't ping phones…" and its phones "working, not checked" until its pinging is recorded too
(ARCHITECTURE §14: until checked, no profile is taken to ping). Once the lead's staging verification (STEP5-STAGING S10) has kept the pinging
on staging's `internal` and ENGINE.md records it, with Connor's go: `ssh prod "$VOX exec -T api python -m app.manage set-monitor demo-sim
pinging=internal"` (it prints the settings: `pinging_profiles` `["internal"]`). Expected: within a minute the demo's pane drops the "doesn't
ping" line and its 22 phones read working (the conference room, 110, stays among the extensions without a phone). Undo: `… set-monitor
demo-sim pinging=` (the line comes back; nothing is mailed either way). If S10 reverted staging's pinging instead, leave `demo-sim` as it is.
**Way back:** the monitor alone:
`ssh prod "$VOX stop monitor"` (the pane, the suite's home line and the feed say the status isn't available; the worker emails
"monitoring stopped" to `OPS_ALERT_EMAIL`, then hourly) and `ssh prod "$VOX up -d monitor"` to start it again; the code: the runbook's
step 3 undo (0015's and 0016's tables stay, unused).

**Checkpoint B: alerts by email.** Needs Connor first: who receives HUEPC's alerts (§9 #6), the email decisions (§9 7a, 7b) and WP1's
departure (2) (a registration collapse reaches customers as each site's own problem, in neutral words), and a Postmark token on the
host. B1, **the shadow week** (`staff`: every email to `OPS_ALERT_EMAIL` only; partners' as copies saying who they were for):
```bash
ssh prod 'grep -c "^POSTMARK_TOKEN=." /opt/photon/vox/.env; grep -c "^MONITOR_ALERTS=" /opt/photon/vox/.env'    # 1 and 0
ssh prod 'cd /opt/photon/vox && cp -p .env .env.bak-step5b && echo "MONITOR_ALERTS=staff" >> .env'
ssh prod "$VOX up -d monitor worker api"                                           # all three recreated with the setting
ssh prod "$VOX exec -T monitor python -c 'from app.config import settings; print(settings.monitor_alerts)'"   # staff
ssh prod "$VOX exec -T api python -c 'from app.config import settings; print(settings.monitor_alerts)'"       # staff
```
The API reads `.env` once, when its container starts, and it is what tells people the mode (Platform → Instances; Settings → Alerts' banner,
"trial week: every email goes to Photon staff only"), so it is recreated with the monitor and the worker: without it Platform still says
`off`, and after B2 customers would see the trial-week banner while their contacts are already emailed. Recreating it costs a few seconds of
API restarts (as a deploy's). Expected: Platform → Instances shows the mode `staff`; the next problems are mailed to `OPS_ALERT_EMAIL` only.
**911 is the exception (December audit VOX-B-3):** in `staff` mode an organization's 911 email (a 911 call, the 911 route down, a rejected
911 address) also goes to the extra addresses set for it (Settings, Alerts). With none set, nobody at the customer is emailed. So before B1
look at which organizations have an extra address, and tell the people there; to have Hickory told of its 911 calls, set its contact there.
B2, **on** (after the week, Connor's go): B1's `grep -c "^POSTMARK_TOKEN=."` again (1), then `ssh prod "cd /opt/photon/vox && sed -i
's/^MONITOR_ALERTS=staff$/MONITOR_ALERTS=on/' .env"`, the same `up -d monitor worker api` and both checks (`on`, then Settings → Alerts
without the trial-week banner). Without `POSTMARK_TOKEN` all three refuse to start on `on`, **the API included** (in production it refuses
any setting `config.production_safe` names), so the token check comes first; if one slipped, `MONITOR_ALERTS=staff` and the same `up -d`
bring them back. Problems already open when alerts are switched on are not mailed (their notices were recorded while off). Optional:
`ALERT_MAIL_STREAM=alerts` once Photon's Postmark account has that stream. **Way back:** `ssh prod 'cd /opt/photon/vox && cp -p
.env.bak-step5b .env'` (or `MONITOR_ALERTS=off`) and `up -d monitor worker api` (the API too, so the pages say alerts are off): what is
queued is not sent (the sender goes by the mode when it sends).

**Checkpoint C: the PhotonConsole feed** (deployed with A: no migration, no service; PhotonConsole itself is unchanged until GATE 5).
C1: an owner or admin of HUEPC (`vox.console.manage`) makes the token under Settings → PhotonConsole connection; it is shown once and is
given to PhotonConsole only at GATE 5 (`contract/console-feed/PHOTONCONSOLE-PROPOSAL.md` §2, C3: kept encrypted there). To look at one
answer first (it holds HUEPC's extensions; delete it after): put `Authorization: Bearer <the token>` in a 0600 file on the runner, then
`curl -sS -H @<that file> https://api.vox.photonind.com/integrations/console/v1/phone-systems > /tmp/huepc-feed.json` and check it with the
contract README's "Checking one answer by hand". C2: GATE 5, PhotonConsole's change, its comparison week, the conversion in place and the
retirement of `photon_ro` and the shim (the proposal; STEP5-PLAN §8, §9 #9; each CT 600 command its own go). **Way back:** revoke the token
on the same page (the next poll gets 401); PhotonConsole's old poller keeps working until the conversion.

## The live engine (FusionPBX on CT 600, 10.10.0.21), since 2026-11-14

**What is installed, with versions and dates: `docs/LIVE-A.md`.** Updated 2026-11-21 (audit VOX-B-19) and 2026-12-22. PhotonVox manages one adopted customer domain (HUEPC) on the production FusionPBX, with the protections
version live (BUILD-LOG 2026-11-14). What it can do there, and how to take it away:

| What | Where | Can |
|---|---|---|
| `photonvox_ro` (GATE 1c, `engine/live/gate-1c.sql`) | Postgres on CT 600, `pg_hba` from 10.2.1.5 only | read 15 tables, column by column, every domain (no SIP passwords, PINs or gateway logins) |
| `photonvox_rw` (`engine/live/gate-rw.sql`) | the same, from 10.2.1.5 only; the instance `live-a` logs in with it | insert, update and delete on nine tables, **every domain**: PhotonVox scopes each statement to its domain, the role does not (audit VOX-B-1; `engine/live/gate-rw-scope.sql`, revised 2026-12-12 for adding domains and proved on a scratch engine, is the fix: applied 2026-12-12) |
| vox-agent (0.6.0 since 2026-12-20; `docs/LIVE-A.md`) | CT 600, 10.10.0.21:8781 (iptables: from 10.2.1.5 on wg-mgmt only), as www-data, writing FusionPBX's cache, and new domains' recordings folders (`engine/live/vox-agent-live.conf`, `vox-agent-live-add-domains.conf`) | `status`, `cache/delete`, `check`, `live`, `backup`, `domain/add`, `domain/remove`, `sound`; HUEPC's domain and those it added (`engine/live/vox-agent-live.env`) |

- **Credentials:** sealed in PhotonVox's database (`SECRETS_KEY`). Copies of record with Connor. The runner still had plaintext copies in
  `~/.config/photonvox/` on 2026-11-17 (audit VOX-B-13): to delete or rotate.
- **Updating the agent:** `agent/install.sh root@10.10.0.21 <key>` keeps `/etc/vox-agent.env` as it is (secret, bind, operations); give a
  bind or operations list only to change it. The update since 0.1.0 refuses emergency and service numbers in `check` and can be limited to
  the managed domains (`VOX_AGENT_DOMAINS`, to add with HUEPC's domain name). Since 2026-11-27 it also has the `live` reading (the
  dashboard's phones online and calls in progress; add `live` to `VOX_AGENT_OPERATIONS`) and its check calls leave no call record
  (until it is installed, each publish leaves one or two records; the dashboard leaves them out from the next deploy).
  Agent 0.3.0 (Step 5 WP3, `agent/CHANGES`; 0.6.0 is installed since 2026-12-20) only adds read-only facts to `status` and `live` for the monitor and
  needs no new line in `/etc/vox-agent.env`. It goes on CT 600 only with Connor's go-ahead (STEP5-PLAN §9 #4), after staging (§6 S4).
- **SIP text messages and XML DTDs are off since 2026-12-22** (every SIP profile, no restart; `docs/ENGINE-CHAT-OFF.md` has the procedure, the way
  back and what it does not close). A SIP profile added on this engine has text messages ON until its row is written.
- **Undo (take PhotonVox's write access away):** `engine/live/gate-rw.sh undo` (drops `photonvox_rw` and its `pg_hba` line), stop and
  disable vox-agent (`systemctl disable --now vox-agent`) and remove its iptables line (backup `rules.v4.bak-vox-8781`); the read role:
  `engine/live/gate-1c.sh undo`. The domain's rows stay as PhotonVox last wrote them; the protections' own undo is `app.manage republish
  <org> 2` (before the access is taken away).
- **Deploys** wait until no version is queued or being published before the worker is recreated (`scripts/deploy.sh`); a version a
  stopped worker left "publishing" is marked failed after 20 minutes, or at once with `app.manage recover <org>`.

## Adding a domain to an engine (built 2026-12-12, branch engine/domain-add, enabled on live-a since 2026-12-21, docs/LIVE-A.md)

A new customer's FusionPBX domain is added by PhotonVox itself, for that domain only (docs/ENGINE.md, "A new domain"). FusionPBX's
`upgrade.php --defaults` is never run again: on a copy of HUEPC it switched on eavesdrop and intercept there and changed 38 of its rows.

    python -m app.manage add-domain <organization id>        (and the first publish of a phone system whose domain is not on its engine)
    python -m app.manage remove-domain <organization id>     the undo, once the phone system's own rows are off the engine

`add-domain`, in order (`app/engine/domains.py`; exit 0 created or already added, 1 refused or undone, 3 stuck):
1. the engine's vox-agent (0.4.0) must allow `backup`, `domain/add` and `domain/remove` (**the per-instance switch: off unless its
   VOX_AGENT_OPERATIONS names them**) and report a FusionPBX version with a reviewed contract (5.5.12); otherwise refused, nothing written;
2. a domain with this id and name that already holds the contract's rows under PhotonVox's ids is "already added" (nothing written); any
   other domain with this id or name: refused;
3. **a backup**: vox-agent `backup`, a full `pg_dump -Fc` of FusionPBX's database on the engine (`/var/lib/vox-agent/backups`, mode 600,
   the newest 10 kept, read back with `pg_restore --list`); if it fails, refused;
4. **one repeatable-read transaction**: fingerprints of every other domain's rows (and of the rows of no domain) in the ten tables a domain
   is made of; the domain claimed in `photonvox_managed_domain` where the engine has the scoped write role; its `v_domains` row and its
   standard dial plans: 23 with 186 details (FusionPBX's 32 and 335 without the 9 `defaults.EXCLUDED`: eavesdrop, the intercepts and the
   others that let one person hear, join or take another's calls; since 2026-12-12); the fingerprints again; the rows read back against the
   contract. Any difference or error: rolled back, nothing written;
5. after the commit: vox-agent `domain/add` (the agent manages the domain from now on, beside VOX_AGENT_DOMAINS, and makes its recordings
   folders as FusionPBX does), then the fingerprints once more. If either fails or anything else changed: **undone** (the domain's rows and
   its row deleted by id and domain, `domain/remove`), and the JSON report says what changed where.

Proved on a scratch engine holding a copy of HUEPC with the live engine's roles and `gate-rw-scope.sql` applied, as `photonvox_rw`
(`engine/scratch/add_domain_proof.py`, 16 of 16): added in about a second (the backup 0.45 s); every row of every other domain and of no
domain identical (a snapshot of every table); the contract exactly, read by FusionPBX's own login; added again writes nothing; refused for
another FusionPBX version and for a name in use; an add whose agent step fails is undone by `photonvox_rw` itself. With calls:
docs/ENGINE.md (23 of 23 the same as a domain seeded by `--defaults`).

**Step 4's demo** ("Step 4's demo on the live engine", below) adds its domain this way: its step 9 is P2-P7 below, its step 10 creates the
phone system in PhotonVox (nothing on the engine yet), and its step 11 is P8, `manage add-domain <Photon's organization id>`, then
`manage drift <Hickory Church>` (0). The command replaces the manual seeding s4 first
planned (a dump, the domain's row by hand, `--defaults` for every domain, HUEPC's fingerprints, the agent's domain list): it makes the
backup, writes the domain's standard rows for that domain only, checks every other domain and tells the agent. Its rollback: `manage
unpublish <org> <domain>`, then `manage remove-domain <org>`.

## Production steps (prepared 2026-12-12; RUN that evening, but the nightly backup). Connor's go per command.

Each command runs from the runner in `~/projects/photonvox` (on `main`). Reads first; then the scoped write
role; then vox-agent 0.4.0 with adding off; then the switch; then the engine backup. HUEPC's drift must read 0 after each step.

**R1 (read) HUEPC as it is today**, for docs/ENGINE.md's coverage and a rerun of the `--defaults` test on today's rows (offline, scratch):

```bash
RUN='import sys; pw=sys.stdin.readline().strip(); g={"__name__": "export"}; exec(sys.stdin.read(), g); g["main"](sys.argv[1], sys.argv[2], sys.argv[3], pw)'
{ cat ~/.config/photonvox/live-ro.pass; cat engine/live/export_domain.py; } \
  | ssh prod "cd /opt/photon/vox && docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T api python -c '$RUN' 10.10.0.21 photonvox_ro 'huepc.%'" \
  > ~/vox-takeover/data/huepc-export-3.json; chmod 600 ~/vox-takeover/data/huepc-export-3.json
ssh prod "cd /opt/photon/vox && docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T db psql -U photonvox -d photonvox -tAc \
  \"select adoption from phone_system where domain_name like 'huepc.%'\"" > ~/vox-takeover/data/huepc-adoption-3.json; chmod 600 ~/vox-takeover/data/huepc-adoption-3.json
PYTHONPATH=api ~/.venvs/photonvox/bin/python engine/live/coverage.py ~/vox-takeover/data/huepc-export-3.json ~/vox-takeover/data/huepc-adoption-3.json
```
Expected: a JSON export of about 340 KB (no secret column: the export's deny list), the adoption (rows without secrets), and the coverage
report. Undo: none (reads; delete the two files when done).

**R2 (read) on CT 600:** its FusionPBX version, the database's size, voicemail and recordings, the logins, the disk:

```bash
ssh py 'pct exec 600 -- bash -s' <<'CT600'
sed -n "s/.*return '\([0-9.]*\)'.*/fusionpbx \1/p" /var/www/fusionpbx/core/software/resources/classes/software.php | head -1
echo "database $(runuser -u postgres -- psql -d fusionpbx -tAc "select pg_size_pretty(pg_database_size('fusionpbx'))")"
du -sh /var/lib/freeswitch/storage /var/lib/freeswitch/recordings; df -h / | tail -1
runuser -u postgres -- psql -d fusionpbx -tAc "select rolname || case when rolsuper then ' (superuser)' else '' end from pg_roles where rolcanlogin order by 1"
CT600
```
Expected: `fusionpbx 5.5.12`; the database in tens of MB; the storage and recordings sizes (the engine backup's size); `fusionpbx
(superuser)`, `photon_ro`, `photonvox_ro`, `photonvox_rw`, `postgres (superuser)`. Undo: none.

**P1 Deploy** `main` (`scripts/deploy.sh`, its backup first as every deploy; its `migrate` service runs A1's 0011, Step 4's 0017 and, since
Step 5 merged, 0015 and 0016 after it (expand only: new tables, and new columns with defaults), and the monitor service starts beside the
worker (Step 5's checkpoint A, below); this is also Step 4's step 5 below). After it a new phone
system on live-a is refused before anything is written ("this engine's vox-agent does not allow adding domains") until P7 (the switch); HUEPC is not
touched (its domain is there). Check: `manage drift <Hickory Church>` → `changed` [], `missing` [], `hand_built_changed` [], and `extra` []
(the drift check now lists dial plans, options, members and boxes added by hand: anything listed is a real hand addition since the
takeover, to look at). Undo: the previous commit with `scripts/deploy.sh`, but its `migrate` service fails on a database at migrations
the old code does not know (0015, 0016): see the runbook's step 3.

**P2 The scripts onto CT 600** (`/root/photon-changes`, where the takeover's are):

```bash
scp engine/live/gate-rw-scope.sh engine/live/gate-rw-scope.sql engine/live/backup_engine.sh engine/live/restore_engine.sh py:/tmp/
ssh py 'set -e; for f in gate-rw-scope.sh gate-rw-scope.sql backup_engine.sh restore_engine.sh; do pct push 600 /tmp/$f /root/photon-changes/$f --perms 0700; rm /tmp/$f; done
  pct exec 600 -- sha256sum /root/photon-changes/gate-rw-scope.sh /root/photon-changes/gate-rw-scope.sql /root/photon-changes/backup_engine.sh'
sha256sum engine/live/gate-rw-scope.sh engine/live/gate-rw-scope.sql engine/live/backup_engine.sh
```
Expected: the same three sums. Undo: `ssh py 'pct exec 600 -- rm /root/photon-changes/{gate-rw-scope.sh,gate-rw-scope.sql,backup_engine.sh,restore_engine.sh}'`.

**P3 (read) the scoped role's check:** `ssh py 'pct exec 600 -- bash /root/photon-changes/gate-rw-scope.sh check huepc.pbx-pa.photoninfra.xyz'`
Expected: the domain's id, `photonvox_rw role: 1`, `the managed list: 0`, `tables with row security: none`, owners `fusionpbx`, the logins
as R2, `domains: 2`. Stop if any table already has row security or the owner is not a superuser.

**P4 A dump before the grant change** (the takeover's script, on CT 600 since 2026-11-14), and its copy on the NAS:

```bash
ssh py 'pct exec 600 -- bash /root/photon-changes/restore_domain.sh dump /root/photon-changes/fusionpbx-pre-scope-20261212.dump'
ssh py 'pct pull 600 /root/photon-changes/fusionpbx-pre-scope-20261212.dump /tmp/pre-scope.dump && chmod 600 /tmp/pre-scope.dump'
scp py:/tmp/pre-scope.dump ~/backups/ct600/fusionpbx-pre-scope-20261212.dump && ssh py 'rm /tmp/pre-scope.dump'
sha256sum ~/backups/ct600/fusionpbx-pre-scope-20261212.dump
```
Expected: the dump's size (about 4 MB or more) and sha256 on CT 600; the same sha256 on the NAS. Undo: none needed (a file).

**P5 The write role held to its own domains (VOX-B-1)**, one transaction, no restart, no `pg_hba` change:
`ssh py 'pct exec 600 -- bash /root/photon-changes/gate-rw-scope.sh apply huepc.pbx-pa.photoninfra.xyz'`
Expected: 31 lines `ok`, no `FAIL` (as proved on the restored copy of live-a, 2026-12-12, after the review: row security on the ten tables;
HUEPC listed "adopted"; FusionPBX's login a superuser, untouched; `photonvox_rw` and `photonvox_ro` still read every domain; `photonvox_rw`
changes HUEPC's rows and no other domain's, no global dial plan, never updates or deletes a domain row it did not create, may add a new one
only after listing it, never under a name in use; and, since FusionPBX picks dial plans by context and by number, not by domain: never a
dial plan of its domain in `global`, `${domain_name}` or another domain's context (nor moved there), a detail only under a dial plan of its
own domain, a number only pointing to its own domain's dial plan and never one another domain holds, in any written form; nothing of the
checks kept). Any `FAIL`: run the undo. Later, any time (read only in effect: its checks run in transactions
that are rolled back): `gate-rw-scope.sh verify huepc.pbx-pa.photoninfra.xyz`.
Then: `manage drift <Hickory Church>` → 0, and PhotonConsole's read: `ssh py 'pct exec 600 -- runuser -u postgres -- psql -d fusionpbx -tAc
"begin; set local role photon_ro; select count(*) from v_domains; rollback"'` → `2`.
Undo: `ssh py 'pct exec 600 -- bash /root/photon-changes/gate-rw-scope.sh undo'` → `removed: row security on 0 of the ten tables,
policies 0, list 0, function 0`.

**P6 vox-agent 0.4.0 on CT 600, adding domains still off** (it carries 0.3.0's read-only facts too: STEP5-PLAN §9 #4 is the same go):

```bash
scp agent/vox_agent.py agent/vox-agent.service py:/tmp/
ssh py 'set -e; d=20261212
  pct exec 600 -- cp -p /opt/vox-agent/vox_agent.py /opt/vox-agent/vox_agent.py.bak-$d
  pct exec 600 -- cp -p /etc/systemd/system/vox-agent.service /etc/systemd/system/vox-agent.service.bak-$d
  pct push 600 /tmp/vox_agent.py /opt/vox-agent/vox_agent.py --perms 0644
  pct push 600 /tmp/vox-agent.service /etc/systemd/system/vox-agent.service --perms 0644
  rm /tmp/vox_agent.py /tmp/vox-agent.service
  pct exec 600 -- systemctl daemon-reload; pct exec 600 -- systemctl restart vox-agent; sleep 2; pct exec 600 -- systemctl is-active vox-agent'
ssh prod 'cd /opt/photon/vox && docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T api python -c "
from sqlalchemy import select
from app import crypto
from app.db import SystemSession
from app.engine.agent import HttpAgent
from app.models import PbxInstance
with SystemSession() as s:
    i = s.execute(select(PbxInstance).where(PbxInstance.name == \"live-a\")).scalar_one()
    st = HttpAgent(i.agent[\"url\"], crypto.unseal(i.agent_secret_sealed)).status()
print({k: st.get(k) for k in (\"agent\", \"fusionpbx\", \"operations\", \"domains_limited\", \"registrations\")})"'
```
Expected: `active`; then `{'agent': '0.4.0' (0.5.0 once Step 5's `lead` is merged: the repository's VERSION), 'fusionpbx': '5.5.12',
'operations': ['cache/delete', 'check', 'live', 'status'],
'domains_limited': True, 'registrations': <about 7>}` (no secret printed). A call in progress is not dropped by the restart (2026-12-10).
Undo: `ssh py 'pct exec 600 -- cp -p /opt/vox-agent/vox_agent.py.bak-20261212 /opt/vox-agent/vox_agent.py; pct exec 600 -- cp -p
/etc/systemd/system/vox-agent.service.bak-20261212 /etc/systemd/system/vox-agent.service; pct exec 600 -- systemctl daemon-reload;
pct exec 600 -- systemctl restart vox-agent'`.

**P7 The switch: live-a allows adding domains** (the per-instance switch; the drop-in lets `domain/add` make the recordings folders):

```bash
scp engine/live/vox-agent-live-add-domains.conf py:/tmp/
ssh py 'set -e; pct exec 600 -- cp -p /etc/vox-agent.env /etc/vox-agent.env.bak-add-20261212
  pct exec 600 -- bash -c "f=/etc/vox-agent.env; awk '\''!/^VOX_AGENT_OPERATIONS=/'\'' \$f > \$f.new
    echo VOX_AGENT_OPERATIONS=status,cache/delete,check,live,backup,domain/add,domain/remove >> \$f.new; cat \$f.new > \$f; rm \$f.new"
  pct push 600 /tmp/vox-agent-live-add-domains.conf /etc/systemd/system/vox-agent.service.d/zz-add-domains.conf --perms 0644
  rm /tmp/vox-agent-live-add-domains.conf
  pct exec 600 -- systemctl daemon-reload; pct exec 600 -- systemctl restart vox-agent; sleep 2
  pct exec 600 -- grep ^VOX_AGENT_OPERATIONS= /etc/vox-agent.env; pct exec 600 -- systemctl show -p ReadWritePaths -p StateDirectory vox-agent'
```
Expected: the operations line; `ReadWritePaths=/var/cache/fusionpbx /var/lib/freeswitch/recordings`; `StateDirectory=vox-agent`; P6's
status read then lists `backup`, `domain/add`, `domain/remove`. (The file is rewritten in place, so it keeps root:www-data 0640.)
Undo: `ssh py 'pct exec 600 -- cp -p /etc/vox-agent.env.bak-add-20261212 /etc/vox-agent.env; pct exec 600 -- rm
/etc/systemd/system/vox-agent.service.d/zz-add-domains.conf; pct exec 600 -- systemctl daemon-reload; pct exec 600 -- systemctl restart vox-agent'`.

**P8 The first domain added** (Step 4's demo organization, once its phone system exists in PhotonVox, which Step 4's step 10 below
creates; this is Step 4's step 11):
`ssh prod 'cd /opt/photon/vox && docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T api python -m app.manage add-domain <organization id>'`
Expected: `"outcome": "created"`, steps allowed, backup (its file name and size), written (23, 186), agent told, `"changed_elsewhere": []`;
then `manage drift <Hickory Church>` → 0. Anything else: the command has undone itself; the report says why. Undo after success:
`manage remove-domain <organization id>` (after the phone system's own rows are off: s4's `unpublish`).

**P9 The engine backup on CT 600** (reads FusionPBX; writes only the backup folder), sealed to the suite's backup certificate, then to the NAS:

```bash
ssh prod 'cat /opt/photon/secrets/backup-cert.pem' > /tmp/backup-cert.pem && scp /tmp/backup-cert.pem py:/tmp/ && rm /tmp/backup-cert.pem
ssh py 'pct push 600 /tmp/backup-cert.pem /root/photon-changes/backup-cert.pem --perms 0644 && rm /tmp/backup-cert.pem'
ssh py 'pct exec 600 -- bash /root/photon-changes/backup_engine.sh /root/engine-backups /root/photon-changes/backup-cert.pem'
```
Expected: the MANIFEST (versions; counts: 2 domains, the extensions, voicemail messages, recordings; the two parts' sizes and sha256;
seconds: the dump about a second). Then to the NAS (`pct pull` each of the three files to `py:/tmp`, `scp` to
`~/backups/ct600/engine-<stamp>/`, compare sha256, remove the `py` copies). Restoring it in a drill needs the backup key (Connor's: it is on
neither machine), or Connor's go for an unsealed one-off moved straight to a scratch engine on an internal network and deleted after
(it holds HUEPC's real SIP passwords). Undo: `ssh py 'pct exec 600 -- rm -r /root/engine-backups'`.

**Not prepared here (proposals):** the nightly engine backup (P9's command from cron on CT 600, or pulled by the Vultr host's nightly
backup, sealed the same way and kept with the others): the suite's OPERATIONS O1. The rebuild onto a Proxmox container for Step 2's
"rebuild onto the staging LXC": staging serves the demo, so a container of its own is Connor's to make (ARCHITECTURE §16).

## The engine's database logins, to only what they need (December audit 2026-12-22, VOX-B-16; NOT run). Connor's go per command.
Three separate changes, each one transaction, no restart, no call touched; any order; staging first where it has the login. `PG()` is
`ssh py "pct exec 600 -- runuser -u postgres -- psql -d fusionpbx -v ON_ERROR_STOP=1 -c $(printf %q "$1")"`.

**1. `photonvox_rw` may not write a command into a dial plan** (`engine/live/gate-rw-commands.sql` lists what is refused, and what is not).
Since P5 the role writes only its own domains; inside them it could still write any action. FusionPBX switches FreeSWITCH's own `system` off
(`disable_system_app_commands`, `disable_system_api_commands`: read on staging), but not a Lua script written into a dial plan, which does the
same. PhotonVox refuses both itself; this is the engine's own refusal, for the day PhotonVox's server is somebody else's.
```bash
scp engine/live/gate-rw-commands.sh engine/live/gate-rw-commands.sql py:/tmp/
ssh py 'for f in gate-rw-commands.sh gate-rw-commands.sql; do pct push 600 /tmp/$f /root/photon-changes/$f --perms 0700; rm /tmp/$f; done'
ssh py 'pct exec 600 -- bash /root/photon-changes/gate-rw-commands.sh check'      # kept: nothing. Every row PhotonVox manages, tried against the rules
ssh py 'pct exec 600 -- bash /root/photon-changes/gate-rw-commands.sh apply'
```
Expected: `ok    none of them is refused`; after `apply` eight `ok` lines and `triggers: 9 (9)`. **A row that `check` names was made by hand:
stop, and look at it**: with the rules on, a publish that has to put that row back would fail. Then a publish on the demo organization, `manage
drift <Hickory Church>` empty. If a publish ever fails with `photonvox_rw may not write this into …`, nothing of it is on the engine; undo, and
report it. Undo: `… gate-rw-commands.sh undo` → `triggers left 0`. FusionPBX's own pages write as before.

**2. `photon_ro` (PhotonConsole) reads no SIP password.** It has `select` on the whole of `v_extensions`, and FusionPBX keeps the passwords there in
plain text. PhotonConsole only counts the rows (`console/api/app/pollers/fusionpbx.py`).
```bash
PG '\dp v_extensions'                                                                          # today: photon_ro=r on the table
PG 'begin; revoke select on v_extensions from photon_ro; grant select (extension_uuid, domain_uuid, extension, enabled) on v_extensions to photon_ro; commit;'
PG "begin; set local role photon_ro; select count(*) from v_extensions where enabled = 'true'; rollback"      # the number, as before
PG 'begin; set local role photon_ro; select count(password) from v_extensions; rollback'                      # permission denied
```
Then PhotonConsole's phone system page still shows the number of extensions after its next poll. Undo: `PG 'grant select on v_extensions to photon_ro'`.
Hickory's passwords were readable by that login until this is run; changing them is the stage 2 work below.

**3. `kamailio_ro`, if it is still there, goes.** It was made for a container (601) that is stopped and unused.
```bash
PG "select rolname, rolcanlogin from pg_roles where rolname = 'kamailio_ro'"                     # no row: done
PG "select count(*) from pg_stat_activity where usename = 'kamailio_ro'"                         # 0, or stop and ask
ssh py 'pct exec 600 -- grep -rn kamailio_ro /etc/postgresql'                                     # its pg_hba line: delete it, then: PG 'select pg_reload_conf()'
PG 'begin; drop owned by kamailio_ro; drop role kamailio_ro; commit;'                            # its grants, then the login; it owns no table
```
`drop owned` also deletes tables the role owns: look first (`PG "select tablename from pg_tables where tableowner = 'kamailio_ro'"` → none).
Undo: none that is worth having; a new login with a new password if container 601 is ever used.

## HUEPC: the 911 route, the engine's listen-in codes, and the standard features (prepared 2026-12-12, revised after the review; RUN 2026-12-12 and 13, 411 left off). Connor's go per command.

Connor approved two changes on 2026-12-12 (docs/ENGINE.md, "HUEPC: the 911 route and the standard features"). The review that followed
found what changes the plan: **the hand-built Emergency-911 is skipped on a call's first hunt but takes 911 and 9911 on any transfer within
the domain** (redial `*870` after a 911 call, `*67911`, `*679911`, `is_transfer`, a blind transfer, and speed dial `*0` once the features
are added), sending HUEPC's outbound caller ID instead of the 911 one; and **live-a's global `*97<ext>` and `*30<n>` dial plans reach into
other calls** in every domain. So: a decision on Emergency-911 first (E1-E3, replacing the old H1-H3, which `import-routes` now refuses),
the global codes switched off (G1-G2), then the standard features (H4-H6). Each command runs from the runner in `~/projects/photonvox`, on
`main` once `huepc/managed-911-features` is merged and deployed (P1). `VOX` and `HUEPC` as below; `<Hickory Church>` is its organization id.

```bash
VOX='cd /opt/photon/vox && docker compose -f docker-compose.yml -f docker-compose.prod.yml'
HUEPC=<Hickory Church>
```

**H0 (read) drift 0 first:** `ssh prod "$VOX exec -T api python -m app.manage drift $HUEPC"`
Expected: `changed`, `missing`, `extra`, `hand_built_changed`, `standard_changed` all `[]` (and `outside_changed` `[]` if a baseline is
kept); `engine_listen_in` lists `intercept-ext-polycom` (290) and `nb-conference` (345) until G1. Anything else is a hand edit since the last
publish: stop and look first. Undo: none (a read).

**E1 Connor's decision (made 2026-12-12)** (docs/ENGINE.md, "What actually carries 911 on HUEPC" and "HUEPC: 911 with a 9"): **retire
Emergency-911** (every 911, dialed or transferred, then takes PhotonVox's emergency route with the 911 caller ID) **and set the site's
outside-line digit to 9**: a 9 before a number is accepted, never needed (nothing dialed without it changes), and 9911 and 9933 reach the
emergency route. **And switch on 211, 511, 611 and 811, not 411** (Connor, the same night: "go ahead and add the N11 numbers. No need for 7 digit dialing"; and
2026-12-13: "split 411 onto its own switch, off for now"): `--information on` in the same two commands, so there is still one publish; never
`--directory-assistance on` here (that is 411: E5). (Not wanted in this publish either: leave `--information on` out of the E2 commands; the dry
run's expected numbers are then the earlier ones, 10 changed, 0 new, 13 of 59 forms changed, and E4 adds them later.) Keeping Emergency-911 under PhotonVox's management is not offered: `import-routes` refuses it, and a publish with it kept
fails its emergency read. Leaving it as it is means skipping E2-E3, and then every publish of HUEPC is refused by its read of the engine's own
dial plans (before anything is written), for good, until the check itself is changed.

**E2 dry run, then apply** (one change: retire Emergency-911, the 9, and 211/511/611/811; 411 stays off). Reads only; the document and the engine are not changed:

```bash
ssh prod "$VOX exec -T api python -m app.manage protect $HUEPC 101 --outside-prefix 9 --information on Emergency-911" > ~/vox-takeover/data/e2-dry-run.json; echo "exit $?"
python3 - ~/vox-takeover/data/e2-dry-run.json <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
print("outside prefix:", d.get("outside_prefix"), "| 211/511/611/811:", d.get("information"), "| 411:", d.get("directory_assistance"), "| retired:", d["retired"], "| blocking:", d["blocking_the_publish"])
print("rows:", d["new_rows"], "new,", d["changed_rows"], "changed")
for x in d["would_write"]: print("  ", x["table"], x["kind"], x["what"], x["columns"])
f = d["forms"]; print("forms:", f["forms"], "|", len(f["changed"]), "changed,", len(f["unchanged"]), "unchanged")
for n, x in f["changed"].items(): print("  ", n, "|", x["what"], "|", x["now"], "=>", x["after"])
print("911/933 read from the plan and from the engine's own dial plans:", [(e["kind"][11:], e["number"], e["ok"]) for e in d["emergency"]])
PY
```
Expected (as on the restored copy of live-a; production's document decides): `exit 0`; `outside prefix: {'after': '9', 'now': None, 'site': …}`;
`211/511/611/811: {'now': False, 'after': True}`; `411: None` (the option is not given, so it is not shown: 411 is not touched); `retired: ['Emergency-911']`; `blocking: []`; **`rows: 18 new, 10 changed`**: the 10 changed are
`v_dialplans` Emergency-911 (`dialplan_enabled`) and the XML of `photonvox.block`, `.emergency`, `.national`, `.service`, `.toll_free`, and
`v_dialplan_details` the destination pattern of `.emergency`, `.national`, `.service`, `.toll_free` (each `^(?:9)?` in front of what is there);
the 18 new are `v_dialplans` `photonvox.information` (1) and its `v_dialplan_details` (17), 28 lines in all in the list; **forms: 59, 21 changed,
38 unchanged**: the 13 changed before the N11 numbers were added, namely 911 (on a transfer: Emergency-911, now `photonvox.emergency` alone) and 9 +
ten digits, 9 + 1 + ten digits, 9 + toll-free, 9 + 911, 9 + 933, 9 + 988, 9 + 711, 9 + 311, 9 + premium 900, 9 + premium 976, 9 + Caribbean and 9 +
international (each from "no route" to the route of the number alone), and **the eight N11 forms: 211, 511, 611, 811 and each with a 9 first,
from "no route" to `photonvox.information` sending the three digits**; **411 and 9411 are not in the list of changed forms: they stay "no route"**
(the 480 they get today); all 8 results of the last line `True`. (A document that already had them on would show `211/511/611/811: {'now': True, …}`
and none of the 18.) For the record, the same command with `--directory-assistance on` added shows 36 new rows (the directory dial plan and its 17
details beside the information ones), 10 changed, 23 of 59 forms changed (411 and 9411 added, from "no route" to `photonvox.directory (order 116)`
sending 411): not what Hickory gets today. **Anything else (another row, a form without a 9 changed, a result `False`, `blocking` not empty):
stop and read the line.** Nothing was written (undo: none).

Then apply, in the draft only (no engine write):
`ssh prod "$VOX exec -T api python -m app.manage protect-apply $HUEPC --outside-prefix 9 --information on Emergency-911"` → `{"information":
{"now": true, "was": false}, "outside_prefix": {"now": "9", "site": …, "was": null}, "protections": true, "retire": ["Emergency-911"]}`; the
adoption's retire list then holds 6 (November's five and this one: retiring is additive). Run again: the same, `"was": "9"` and the information
`"was": true` (nothing changes). Undo before E3: `protect-unretire $HUEPC Emergency-911`, and `protect-apply $HUEPC --outside-prefix none
--information off` (the draft's prefix cleared and 211/511/611/811 off; nothing else needed).

**E3 publish it, with the domain's checksums around it** (the first line records the version published now, which the undo needs):

```bash
ssh prod "$VOX exec -T api python -m app.manage show $HUEPC" > ~/vox-takeover/data/show-pre-e3.json
ssh py 'pct exec 600 -- bash /root/photon-changes/restore_domain.sh checksum huepc.pbx-pa.photoninfra.xyz' > ~/vox-takeover/data/checksum-pre-e3.txt
ssh prod "$VOX exec -T api python -m app.manage publish $HUEPC '911 with a 9; Emergency-911 retired; 211, 511, 611 and 811'"
ssh py 'pct exec 600 -- bash /root/photon-changes/restore_domain.sh checksum huepc.pbx-pa.photoninfra.xyz' > ~/vox-takeover/data/checksum-post-e3.txt
diff ~/vox-takeover/data/checksum-pre-e3.txt ~/vox-takeover/data/checksum-post-e3.txt
ssh prod "$VOX exec -T api python -m app.manage drift $HUEPC"
```
Expected: `"state": "ready"`, 13 checks all `"ok": true` (4 numbers and a premium number as in the takeover's kind, `emergency, read` for 911 933 9911 9933,
`emergency, live read` for the same four: never dialed); the diff shows **`v_dialplans` and `v_dialplan_details` lines only**; drift all `[]`
(`engine_listen_in` still lists the two global codes until G1); the checks are the same 13 with the N11 numbers on (nothing ever calls them: the
information route adds no check). Run the publish again: `ready`, and a checksum diff of nothing. On the restored copy: exactly those 28 rows
(10 changed, 18 new) differed in a snapshot of all 119 tables, the second publish changed none, drift 0; then every form as the dry run said
(docs/ENGINE.md has the table), 911, `*870` after 911 and `*67911` all took `photonvox.emergency`, 9911 and 9933 too, and each of 211,
511, 611 and 811, with and without a 9, took `photonvox.information` and sent its three digits (the bridge to the carrier failed there, as nothing
was reachable), and **411 and 9411 reached no dial plan, as before (480)**.

**If the publish says `"state": "failed"`, do not stop at "nothing needs undoing": that is true of the first case only.** Read the version's
`error` (`manage show $HUEPC`, the last of `versions`), then the drift, then decide:
1. The error ends **"refused before anything was written to the engine"**: the read of the engine's own dial plans refused it (it names the form
   and the dial plan). The engine, its cache and PhotonVox's record are as before the attempt: the checksum diff is empty. The retirement and
   the prefix and 211/511/611/811 stay staged (protect-apply put them in the draft and the adoption, and a failed publish does not take them out):
   fix the cause and run `publish` again, or take them out with E2's undo (`protect-unretire`, `protect-apply --outside-prefix none --information off`).
2. The error ends **"version N restored"** (N is the version before, as in `show-pre-e3.json`): the engine took E3's rows, something after the
   write failed (the cache clear, one of the checks), and PhotonVox wrote version N back **from the adoption as it is now**. That adoption already
   retires Emergency-911, so the engine now holds the old routes (no 9) and **Emergency-911 switched off**: neither the state before E3 nor E3.
   911 itself is carried by `photonvox.emergency` (on a transfer too: `*870` after 911, `*67911`); 9911 and 9933 are still at 480, and 9911 on
   a transfer now reaches nothing either (Emergency-911 took it before). On the restored copy exactly this was the result: one row different from
   before the attempt (Emergency-911's `dialplan_enabled`), four re-entering forms different. `drift` shows it clean. Either run `publish` again once the cause is
   gone (it writes E3 whole), or run the full undo below.
3. The error says **"putting the previous version back failed too"**: the engine may hold E3's rows or the old ones, and FreeSWITCH's cache of
   the dial plans may be stale. Do not retry blind: look at `drift` (`changed`, `missing`) and the checksum diff, then run `publish` again (it
   writes everything and clears the cache) or the full undo below, and read the checksums again after.
Check (Connor, optional, with Hickory's okay; **never 911, 933 or 988**): from a desk phone, your own mobile with a 9 first and again without it:
both ring it, showing the church's number.

**Undo of E2-E3, in this order** (a publish with Emergency-911 on is refused, so the undo switches it on last):
```bash
ssh prod "$VOX exec -T api python -m app.manage protect-unretire $HUEPC Emergency-911"
V=$(python3 -c "import json,os; print(json.load(open(os.path.expanduser('~/vox-takeover/data/show-pre-e3.json')))['published_version'])")
ssh prod "$VOX exec -T api python -m app.manage republish $HUEPC $V 'undo: 911 with a 9 and 211, 511, 611 and 811'"
ssh py 'pct exec 600 -- bash -c "runuser -u postgres -- psql -d fusionpbx -v ON_ERROR_STOP=1 -qtAX -c \"update v_dialplans set dialplan_enabled = true, update_date = now() where dialplan_name = '\''Emergency-911'\'' and domain_uuid = (select domain_uuid from v_domains where domain_name = '\''huepc.pbx-pa.photoninfra.xyz'\'') and not dialplan_enabled returning dialplan_name\"; rm -f /var/cache/fusionpbx/dialplan.huepc.pbx-pa.photoninfra.xyz"'
ssh prod "$VOX exec -T api python -m app.manage drift $HUEPC"
```
`$V` is the version recorded by E3's first line, never a guess: a failed or retried E3 attempt takes version numbers of its own, and `republish`
refuses a version that was not published (a failed or queued one: "version N is failed, not one that was published"). Expected:
`unretired`/`switch_on` with Emergency-911's id; `"state": "ready"` (9 checks); `Emergency-911`; drift all `[]` with `hand_built_changed` `[]`.
On the restored copy: every row of every table as before E2, but for FusionPBX's dates (0 rows differ; the `photonvox.information` dial plan and its details are gone), every form as before (9911, 9933 and the eight N11 forms at
480 again). Until HUEPC is retired again, a publish of it is refused (E1). **This is not a full return to the state before step 3** (step 13).

**E4 211, 511, 611 and 811 on their own** (optional: only when E2 was run without `--information on`, or after an undo that took them away; needs E3
done; [quiet hour]; docs/ENGINE.md, "HUEPC: the N11 numbers", proves it as a second stage on the restored copy; 411 is not in it: E5). Dry run, apply, publish:

```bash
ssh prod "$VOX exec -T api python -m app.manage protect $HUEPC 101 --information on" > ~/vox-takeover/data/e4-dry-run.json; echo "exit $?"
ssh prod "$VOX exec -T api python -m app.manage protect-apply $HUEPC --information on"
ssh prod "$VOX exec -T api python -m app.manage show $HUEPC" > ~/vox-takeover/data/show-pre-e4.json
ssh py 'pct exec 600 -- bash /root/photon-changes/restore_domain.sh checksum huepc.pbx-pa.photoninfra.xyz' > ~/vox-takeover/data/checksum-pre-e4.txt
ssh prod "$VOX exec -T api python -m app.manage publish $HUEPC '211, 511, 611 and 811'"
ssh py 'pct exec 600 -- bash /root/photon-changes/restore_domain.sh checksum huepc.pbx-pa.photoninfra.xyz' > ~/vox-takeover/data/checksum-post-e4.txt
diff ~/vox-takeover/data/checksum-pre-e4.txt ~/vox-takeover/data/checksum-post-e4.txt
ssh prod "$VOX exec -T api python -m app.manage drift $HUEPC"
```
Expected: the dry run's `information` `{"now": false, "after": true}`, **`new_rows` 18, `changed_rows` 0**, `new_dialplans` `["photonvox.information"]`,
`blocking_the_publish` `[]`, **59 forms: 8 changed** (211, 511, 611, 811 and each with a 9 first, each from "no route" to
`photonvox.information (sends <the three digits>)`), 51 unchanged (411 and 9411 among them: still "no route"), all 8 emergency results ok (read it with E2's summary script; its `outside prefix:` shows `None` here, since E4 does not give the option); the apply
`{"information": {"now": true, "was": false}, "protections": true, "retire": []}`; the publish `"state": "ready"` with the same 13 checks, all ok;
the checksum diff **`v_dialplans` and `v_dialplan_details` lines only**; drift all `[]`. On the restored copy: exactly those 18 rows, new, and no
other row of any table; the result is row for row the one E2-E3 with `--information on` gives. (With `--directory-assistance on` added to the dry
run, for the record: `new_rows` 36, `changed_rows` 0, `new_dialplans` `["photonvox.directory", "photonvox.information"]`, 10 of 59 forms changed, 49
unchanged: both on at once, not what Hickory gets today.)
Undo: `V=$(python3 -c "import json,os; print(json.load(open(os.path.expanduser('~/vox-takeover/data/show-pre-e4.json')))['published_version'])")`, then
`ssh prod "$VOX exec -T api python -m app.manage republish $HUEPC $V 'undo: 211, 511, 611 and 811'"` → `ready`; the information dial plan and its
details are gone (every row as before E4, 0 rows differ on the copy), the eight forms at 480 again, drift `[]`. (Also possible, not run on the copy,
unit-tested: `protect-apply $HUEPC --information off`, then `publish`.)

**The 411 caveat (Connor's decision, 2026-12-13: 411 on a switch of its own, off for now; nothing in the code prices a call).** 411 (directory
assistance) is typically billed to the account per call by the carrier, often a dollar or more, and PhotonVox has no spend breaker yet
(ARCHITECTURE §15) to count or stop it; directory assistance can also connect the caller onward to the number it finds, and that second leg is the
carrier's, not routed through PhotonVox's block route (the organization's own block list takes `+` and a country code or a ten-digit number, so
no entry can name the three-digit code, and cannot stop the second leg). So **411 has its own switch, `calling.directory_assistance`, off by
default for every phone system and off for Hickory**: with E2 as written, 411 and 9411 stay at "no route" (the 480 they get today), and
211, 511, 611 and 811 (on `calling.information`) go out. 211 and 511 and 811 are free calls in the usual case; 611 reaches the carrier's own
service desk (all of this is general carrier practice: HTC's terms were not looked up). Whether HTC accepts any of the four as three digits
on the trunk is not known: nothing was ever dialed to HTC from PhotonVox (the same is true of 988, 711 and 311, live since 2026-11-14), so the
first call tells. Suggested check (Connor, with Hickory's okay, after step 13): 211 and 811 from a desk phone, with and without a 9; **not 611**
(it would ring HTC's service desk); and, only after E5, 411 is the one that costs. A number the carrier does not take fails on that call alone:
the phone gets a busy or an unavailable tone, nothing else changes.

**E5 411 on, later** (Connor's call, when he wants Hickory's phones to be able to dial 411, with or without a 9; needs E3 done and, if 211 and
the others are wanted too, E2 with `--information on` or E4; [quiet hour]; docs/ENGINE.md proves it as the third stage on the restored copy).
It writes one more dial plan, `photonvox.directory` (order 116), and nothing else: not one row of the information route changes. Dry run, apply,
publish, with the same checksums around it:

```bash
ssh prod "$VOX exec -T api python -m app.manage protect $HUEPC 101 --directory-assistance on" > ~/vox-takeover/data/e5-dry-run.json; echo "exit $?"
ssh prod "$VOX exec -T api python -m app.manage protect-apply $HUEPC --directory-assistance on"
ssh prod "$VOX exec -T api python -m app.manage show $HUEPC" > ~/vox-takeover/data/show-pre-e5.json
ssh py 'pct exec 600 -- bash /root/photon-changes/restore_domain.sh checksum huepc.pbx-pa.photoninfra.xyz' > ~/vox-takeover/data/checksum-pre-e5.txt
ssh prod "$VOX exec -T api python -m app.manage publish $HUEPC '411'"
ssh py 'pct exec 600 -- bash /root/photon-changes/restore_domain.sh checksum huepc.pbx-pa.photoninfra.xyz' > ~/vox-takeover/data/checksum-post-e5.txt
diff ~/vox-takeover/data/checksum-pre-e5.txt ~/vox-takeover/data/checksum-post-e5.txt
ssh prod "$VOX exec -T api python -m app.manage drift $HUEPC"
```
Expected: the dry run's `directory_assistance` `{"now": false, "after": true}` (E2's summary script prints it as `411:`; it has no `information` key, so
`211/511/611/811: None`), **`new_rows` 18, `changed_rows` 0**, `new_dialplans` `["photonvox.directory"]`, `blocking_the_publish` `[]`, **59 forms: 2
changed** (411 and 9411, each from "no route" to `photonvox.directory (order 116)` sending 411), 57 unchanged, all 8 emergency results ok; the
apply `{"directory_assistance": {"now": true, "was": false}, "protections": true, "retire": []}`; the publish `"state": "ready"` with the same
13 checks, all ok (nothing ever calls 411); the checksum diff **`v_dialplans` and `v_dialplan_details` lines only**; drift all `[]`. On the
restored copy: exactly those 18 rows, new, and no other row of any table. A first call to 411 is a charge: do it once, deliberately, from a
desk phone, and read the carrier's next invoice for what it cost. If 211 and the others were not switched on, E5 does not switch them on:
`--information` and `--directory-assistance` are separate, and either one can be given without the other.
Undo: `V=$(python3 -c "import json,os; print(json.load(open(os.path.expanduser('~/vox-takeover/data/show-pre-e5.json')))['published_version'])")`, then
`ssh prod "$VOX exec -T api python -m app.manage republish $HUEPC $V 'undo: 411'"` → `ready`; the directory dial plan and its details are gone
(every row as before E5, 0 rows differ on the copy), 411 and 9411 at 480 again, drift `[]`. (Also possible, unit-tested:
`protect-apply $HUEPC --directory-assistance off`, then `publish`.) If E2 and E5 are wanted together, `--information on --directory-assistance
on` in E2's two commands is one change with both routes (36 new rows, 23 of 59 forms), proved on the copy as the same engine as the two steps.

**G1 The engine's global listen-in codes switched off** (both domains: these are every domain's; FusionPBX's upgrade may switch them back
on, which G2's baseline then reports). First read: `ssh py 'pct exec 600 -- runuser -u postgres -- psql -d fusionpbx -tAc "select dialplan_name, dialplan_order, dialplan_enabled from v_dialplans where domain_uuid is null and dialplan_name in ('\''intercept-ext-polycom'\'', '\''nb-conference'\'')"'`
(expected: both, orders 290 and 345, `t`). Then:

```bash
ssh py 'pct exec 600 -- bash -s' <<'CT600'
set -euo pipefail
runuser -u postgres -- psql -d fusionpbx -v ON_ERROR_STOP=1 -qtAX -c "update v_dialplans set dialplan_enabled = false, update_date = now() where domain_uuid is null and dialplan_context = 'global' and dialplan_name in ('intercept-ext-polycom', 'nb-conference') and dialplan_enabled returning dialplan_name, dialplan_uuid"
find /var/cache/fusionpbx -maxdepth 1 -name 'dialplan.*' ! -name 'dialplan.public.*' ! -name 'dialplan.mode' ! -name 'dialplan.destination' -print -delete
CT600
```
Expected: the two names and ids, then the cleared cache files (`dialplan.huepc.pbx-pa.photoninfra.xyz`, `dialplan.10.10.0.21` if cached).
Then `manage drift $HUEPC`: `engine_listen_in` `[]`. What it closes: `*97<ext>` took another extension's ringing call with no PIN, and its
script, `intercept.lua`, takes **any** call whose uuid an INVITE's `X-intercept_uuid` header names (answered calls, other domains' calls,
before any PIN check); `*30<n>` let anyone join conference n. `*97` alone (voicemail) is another dial plan and keeps working. Proved on the
restored copy with this exact command: `*97102` and `*3012` reach no dial plan after it, `*97` still reaches voicemail.
Check (Connor, optional): `*97` from a desk phone still reaches voicemail. Undo: the same `update` with `dialplan_enabled = true … and not
dialplan_enabled`, and the same `find … -delete`.

**G2 The baseline of what is outside HUEPC's rows, taken after G1:** `ssh prod "$VOX exec -T api python -m app.manage watch-outside $HUEPC"`
Expected: the counts of global dial plans and details and of HUEPC's recordings. From then on the drift check reports any global dial plan
changed, removed or added (`outside_changed`), so a FusionPBX upgrade that switches the two back on marks HUEPC changed. Undo: none needed.

**H4 vox-agent may back up** (the standard features take a backup first; skip if P7 is done, which adds `backup` with adding domains).
Needs P6 (vox-agent 0.4.0). Adds `backup` only, not `domain/add`:

```bash
ssh py 'set -e; pct exec 600 -- cp -p /etc/vox-agent.env /etc/vox-agent.env.bak-features-20261212
  pct exec 600 -- bash -c "f=/etc/vox-agent.env; awk '\''!/^VOX_AGENT_OPERATIONS=/'\'' \$f > \$f.new
    echo VOX_AGENT_OPERATIONS=status,cache/delete,check,live,backup >> \$f.new; cat \$f.new > \$f; rm \$f.new"
  pct exec 600 -- systemctl restart vox-agent; sleep 2; pct exec 600 -- systemctl is-active vox-agent
  pct exec 600 -- grep ^VOX_AGENT_OPERATIONS= /etc/vox-agent.env'
```
Expected: `active` and the operations line. P6's status read then lists `backup`. Undo: `ssh py 'pct exec 600 -- cp -p
/etc/vox-agent.env.bak-features-20261212 /etc/vox-agent.env; pct exec 600 -- systemctl restart vox-agent'`.

**H5 (read) the standard features, as a dry run:** `ssh prod "$VOX exec -T api python -m app.manage standard-features $HUEPC"`
Expected: `"fusionpbx": "5.5.12"`, 22 entries in `add` (on: domain-variables, speed_dial, default_caller_id, user_hold_music,
default_hold_music, page-extension, number_queue, wake-up, valet_park, valet_park_auto, call_screen, ring-group-forward; off: call-limit,
call_block, default_language, caller_id, page, disa, valet_park_in, valet_park_out, operator, extension_queue), `"details": 178`,
`"already_there": ["recordings"]`, `"photonvox_added_before": 0`, **`"conflicts": []`** (the domain's numbers, the engine's global dial
plans' codes, and the calls out on a first hunt and on a transfer: read again on the copy after the review's changes, still none), 9
`excluded` (eavesdrop, intercept-ext, group-intercept: listen-in; user_record, record_all, nway_conference, conf-xfer, bind_digit_action,
provision: not sure), and 5 `before_the_routes` lines (domain-variables, speed_dial, default_caller_id, user_hold_music,
default_hold_music: continuing, they only set variables). Any conflict or other counts: stop. Do H6 after E1-E3 (or after the decision to
leave Emergency-911 as it is: speed dial `*0` is then one more transfer path into it). Undo: none (a read).

**H6 add them:** `ssh prod "$VOX exec -T api python -m app.manage add-standard-features $HUEPC"; echo "exit $?"`
Expected: `exit 0`, `"outcome": "added"`, steps `allowed` (agent 0.4.0, FusionPBX 5.5.12), `backup` (`<stamp>-pre-features-huepc.pbx-pa.photoninfra.xyz.dump`,
about 4.3 MB), `written` (22 dial plans, 178 details), `cache cleared`; `"changed_elsewhere": []`. Then `manage drift $HUEPC`: all `[]`,
`standard_changed` included (the drift check compares these 22 with the reviewed contract from now on: one switched on or edited by hand,
call-limit say, shows there and marks HUEPC changed; a publish does not put them back, `remove-standard-features` then
`add-standard-features` does).
Exit 1, outcome `refused` or `undone`: the rows are not on the engine (an undone report says so; if its last step is `cache not cleared`,
clear the named entry with vox-agent's `cache/delete`, or wait for it to expire). Exit 3 (`stuck`): only when the undo's delete itself
failed: the rows are still there; run `remove-standard-features` (it removes only PhotonVox's ids). Restoring the whole database from the
backup it names (`/var/lib/vox-agent/backups/`) is the last resort: it would roll back everything on live-a since, both domains.
Run again: `"already added"`, nothing written.
Check (Connor, optional, with Hickory's okay; **never 911, 933 or 988**): a call between two desk phones, `*97` (voicemail), a call parked
on `*5900` and picked up with the slot announced (`*5901`) from another phone.
Undo: `ssh prod "$VOX exec -T api python -m app.manage remove-standard-features $HUEPC"` → `"outcome": "removed"`, steps `backup`,
`removed` (22), `cache cleared`; drift all `[]`. On the restored copy that left every row of every table as before.

E3 and H6 work with the write role held to its own domains (P5, as revised after the review) or without it (proved both ways on the
restored copy).

**Found, not prepared as a change (Connor's decision):**
- **9911 and 9933** (decided and built: E2-E3, a 9 accepted before any number): nothing else is open about them. **211, 511, 611 and 811**
  (decided 2026-12-12 and built: E2-E3 with `--information on`, or E4; ARCHITECTURE decision 34) and **411** (a switch of its own, off for
  Hickory, decided 2026-12-13; E5 turns it on): the 411 caveat above is the open part. Not
  built, and not wanted ("No need for 7 digit dialing", Connor, 2026-12-12): 7-digit dialing (no route today, with or without a 9; 724 should
  need ten digits anyway).
- New domains no longer get eavesdrop, the intercepts and the other 6 (`manage add-domain`, since this branch): the document's eavesdrop
  and intercept switches then have nothing to switch there, and FusionPBX's per-extension recording does not work there.

## Step 4's demo on the live engine: the production steps (prepared 2026-12-12; done another way on 2026-12-21, on Telnyx: docs/TELNYX.md, docs/LIVE-A.md)

The demo (Connor, 2026-12-12): a real Photon organization on **live-a (CT 600)** with a real HTC number; scan a boxed GRP2602G at
vox.photonind.com, pick a user, Add; the phone provisions from GDMS, registers and calls. Staging is not used (it has no public SIP path).
**This is the first phone system PhotonVox builds itself on the live engine, beside HUEPC.** Nothing below has been run. Each step is
**Connor** (only he can) or **agent** (an agent may run it after Connor's go for that step; commands on CT 600 go through `py` and need his go
per command). Order matters.

**What can touch HUEPC, and how each is contained:**

| What | Touches HUEPC? | Containment |
|---|---|---|
| The publish's rows (extensions, voicemail, dial plans, destinations) | No: every row carries the new domain's uuid; a public (inbound) dial plan only for the new number, and the writer refuses a number another domain already answers | The drift check on HUEPC after (must stay 0) |
| Cache clears | No: only the new domain's keys and the new number's `dialplan.public.*` entries | — |
| Gateways, SIP profiles, access lists | No: live-a's upstreams are its own (`apply` is refused for it); the new routes use HTC's existing gateway by id; no rescan or restart | — |
| **Adding the new domain** (`manage add-domain`, "Adding a domain to an engine" above; FusionPBX's `upgrade.php --defaults` is never run) | No: PhotonVox writes the domain's row and its standard rows itself, for that domain only | A backup through vox-agent first; one transaction that proves every other domain's rows unchanged; undone on any failure; HUEPC's drift after (0) |
| The new domain's 911 route | Shares HTC's trunk, as HUEPC's does | The new number's 911 address must be on file with HTC before any call (step 3) |
| vox-agent managing the new domain (0.4.0's `domain/add`: kept in its state directory beside `VOX_AGENT_DOMAINS`, which stays HUEPC's) | No change to HUEPC's checks or readings | `/etc/vox-agent.env` backed up before P7's switch; a restart does not drop calls (2026-12-10) |
| Enrolling a phone | No: a new GDMS site and the new domain's SIP server; HUEPC's adopted phones are only read | Adopted phones refuse every change |
| `photonvox_rw` writes every domain (audit VOX-B-1) | Possible only through a PhotonVox bug | `engine/live/gate-rw-scope.sql` (P5 above, step 9) makes Postgres refuse it; `add-domain` lists the new domain in `photonvox_managed_domain` itself |

**The steps:**

1. **Connor: the organization.** In the directory: Photon's own organization (or a demo one) with **vox** switched on, and a **site whose
   address is where the demo phone will physically sit** (its 911 address). If the phone sits on Connor's home LAN (172.25.4.0/24, not a
   business network), say so: the phone only calls out to public addresses (as HUEPC's phones do), but 911 then sends that home address.
   Rollback: switch vox off.
2. **Connor (or agent): the 911 address,** validated for that site (Platform → 911, or `manage set-911`). Rollback: none needed (a record).
3. **Connor: a number from HTC,** routed by HTC to live-a's trunk like HUEPC's, and **its 911 address registered with HTC** at the site
   (PhotonVox sends HTC the request after the first publish, decision 31; Connor confirms). Then staff assign it to the organization
   (`PUT /platform/numbers/<number>`). Rollback: unassign; HTC releases the number.
4. **Connor: GDMS.** The production organization is "PhotonVox" (196883); its API user's key is in `~/keys/gdms.env` (no `GDMS_ORG_ID` line, and
   the account now sees three organizations, so add `GDMS_ORG_ID=196883` and `GDMS_ROOT_SITE_ID=836355` ("Photon"), or let the agent add them on
   standard input). **The go for the first GDMS writes** (a site, a SIP server, an account, the device, line 1).
5. **Agent: deploy** `main` by `scripts/deploy.sh` (P1 above; backup first, as every deploy). It carries everything on `main` since
   2026-12-11 that is not deployed (A1's packages, Step 5's pure rules and Console feed contract, vox-agent 0.4.0 in the repository; A1's
   migration 0011 and Step 5's 0015/0016 if merged by then), Step 4's migration 0017 (new tables only), the Phones pages and nginx's
   `camera=(self)`, and add-domain (refused on live-a until P7, the switch at the end of step 9). Rollback: the previous commit with `scripts/deploy.sh`; the new tables stay, unused (its `migrate` fails on the newer database: the runbook's step 3).
   **Never `alembic downgrade` to undo one step:** the chain is 0010 → 0011 (A1) → 0017 (Step 4) → 0015 → 0016 (Step 5), so A1's former database
   switch `downgrade 0010` also drops the GDMS connection, sites, SIP servers and accounts PhotonVox made, its phones and enrollments
   (the objects stay in GDMS with nothing tracking them) and Step 5's monitoring. A1 is switched off without a downgrade (A1-PLAN §16).
6. **Agent: GDMS connected:** `{ cat ~/keys/gdms.env; echo GDMS_ORG_ID=196883; echo GDMS_ROOT_SITE_ID=836355; } | ssh prod 'cd /opt/photon/vox && docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T api python -m app.manage gdms set'`
   (the file goes through standard input, never a command line; the output lists names and lengths only), then `gdms check` (read only).
   Rollback: `gdms off`.
7. **Agent: HUEPC's phones adopted** (read only toward GDMS): `manage gdms adopt <Hickory Church org id> 836356 <its site id>`; the report
   lists each phone and its extension; run again when the HT801 (701) has moved. Rollback: none needed (records only; nothing is sent to the
   phones).
8. **Connor gives / agent sets how phones reach live-a:** `manage set-sip-access live-a transport=udp port=5060 outbound_proxy=<the public
   name or address HUEPC's phones use>`. With an outbound proxy the new SIP domain (`<random>.sip.photoninfra.xyz`) need not resolve; or Connor
   adds a `*.sip.photoninfra.xyz` record to live-a. Rollback: `set-sip-access live-a outbound_proxy=`.
9. **Connor's go per command: the engine made ready to add domains,** P2-P7 above: the scripts onto CT 600, the scoped role's check, a
   dump, the write role held to its own domains (`gate-rw-scope.sh apply`; `add-domain` needs its grant on `v_domains`), vox-agent 0.4.0,
   and live-a's switch (`backup`, `domain/add`, `domain/remove`). HUEPC's drift 0 after each. Rollback: each step's undo there.
10. **Agent: Photon's phone system created** in PhotonVox, nothing on the engine yet: Phone system → Start in the app as the organization's
    owner (or `POST /tenants/<org>/phone-system`). PhotonVox places it on live-a (the active engine in its region) and picks its domain
    (`<6 random characters>.sip.photoninfra.xyz`); `manage show <org>` prints it. `manage add-domain` (step 11) refuses an organization
    with no phone system ("this organization has no phone system"). Rollback: none needed (a record in PhotonVox only).
11. **Agent, after Connor's go: the domain added** (P8 above): `manage add-domain <Photon's organization id>` (a backup through vox-agent,
    the domain's row and its 23 standard dial plans (FusionPBX's 32 without the 9 listen-in and unsure ones, `defaults.EXCLUDED`) for that domain only, proved to change no other domain, the agent told; undone by
    itself on any failure), then `manage drift <Hickory Church>` 0. Do not skip to step 12 if it fails: a first publish adds the domain by
    itself, without this step's separate check. Rollback: `manage remove-domain <org>` (step 12's rollback first if anything was published).
12. **Agent: build and publish Photon's phone system** in the app (one user, the number ringing them, the site's 911): the publish writes only
    the new domain, its check calls stay inside the engine (911 and 933 are read, never dialed); then HUEPC's drift (0) and one internal test
    call on HUEPC (101 → 100, as after the takeover). Rollback: `manage unpublish <org> <domain>` (every row PhotonVox wrote removed; the
    domain's row and standard dial plans stay, empty), then `manage remove-domain <org>` (11's rollback).
13. **Connor: the enrollment test** with the boxed GRP2602G and his phone: Add phones → scan → user → Add; plug the phone in on a network with
    internet; watch the card go Added → Online → Registered; call the number; call out. Rollback: Remove on the card (deletes the device in
    GDMS); the extension stays.
14. **Optional, agent: GDMS's push** (`manage gdms push https://api.vox.photonind.com`; a GDMS change, Connor's go). Without it new phones are read
    every 20 seconds anyway. Rollback: `gdms push` again (a new token) or remove the subscription in GDMS.

**Not needed for the demo:** an mgmtnet change (5432 and 8781 are granted), Google's text-to-speech (no menu in the demo). The write role
change (P5) and vox-agent 0.4.0 (P6, which carries 0.3.0's read-only facts too) are needed now: adding the domain goes through them.

## Hickory fully managed, stage 1: the add user/phone demo (written 2026-12-13 by `hickory/full-management`; deployed 2026-12-13, Hickory's phones adopted; the add-and-remove demo was made on another organization). Connor's go per command.

Connor (2026-12-13): "Let's do option 3 so I can demo an add user/phone flow", and: the demo phone "will not sit anywhere, really. It'll get
enrolled and then removed." Stage 1 is what the demo needs and is safe on its own: **deploying it changes nothing on any live phone, extension or
dial plan** (the code, six columns that default to empty or off, and one new table, `password_rotation`; no engine, GDMS or phone is touched until someone clicks Add). **Stage 1
and stage 2 are one branch and deploy together:** the stage 2 command (`manage gdms manage-phones`) is on the server after the deploy and does nothing until an operator runs it. Design: ARCHITECTURE decision
35, docs/GDMS.md §4b, docs/ENGINE.md "Hickory fully managed". Hickory's organization is `HUEPC=1fe5a7d9-9b71-493c-a0a9-4ce5616a07ba`; its phone
system `5c783ad9-13dc-481e-b3f7-25ad8701e1a0`. As above, `… manage <command>` is short for `ssh prod "$VOX exec -T api python -m app.manage <command>"`.

**What has to be true first** (each is a step of Connor's runbook above; this section adds nothing to them):

- **Step 13 (E2 + E3) is done: Emergency-911 retired and the 9 accepted.** Until then every publish of HUEPC, this one included, is refused by the
  read of the engine's own dial plans, before anything is written. Adding a user publishes HUEPC.
- Steps 3 (the deploy) and 6-7 (GDMS connected, HUEPC's phones adopted: done 2026-12-13) are done. The demo phone is **not in another GDMS account**
  (error 30011 says so on the card), and **its serial matches its MAC** (30010).
- **The phone's place.** A phone enrolled at Hickory's site sends Hickory's validated 911 address on a 911 call, wherever it really is. The add
  screen says so and asks you to confirm; PhotonVox has no way to limit one phone's calling (the document and the compiler have no per-user class:
  none was invented). So: **never dial 911 from the demo phone unless it is at the church**, and unplug it before it leaves. If it must be
  powered anywhere else while enrolled, say so first: the choice then is a demo site with its own validated address (Platform → 911) instead of
  Hickory's.

**H1 (read) Where Hickory stands** [any time]:
`… manage show $HUEPC` → `"adopted": true`, `status` `ready`, the latest version `ready`; `… manage drift $HUEPC` → `changed`, `missing`, `extra`,
`hand_built_changed`, `standard_changed` and `outside_changed` all `[]` (the sixth list is there once G2's `watch-outside` baseline exists, as it does on live-a; the scratch proof was run with that baseline too); `… manage gdms check` → a token ok, three organizations, devices. Stop on anything else. Undo: none.

**H2 Deploy this branch once it is on `main`** [tonight; no customer impact] (step 3's way: `scripts/deploy.sh` from a clean checkout beside `photon-ui`;
its backup runs first). `migrate` runs **0018** (six new columns that default to empty or off: nothing the old code notices) **and 0019** (one new table, `password_rotation`, which holds nothing until stage 2's command is run; the system's own, the API's role has no policy on it). Expected: the build, `api 200`, `web
200`, `deployed <sha>`; `… alembic current` (as `ssh prod "$VOX exec -T api alembic current"`) → `0019 (head)`; then H1 again. The Phones page now offers
the warning and the confirmation; Hickory's seven adopted phones still say "Adopted" and "Changed only by Photon" and still refuse every change.
Undo: the previous commit with `scripts/deploy.sh` (0018 only added columns with defaults and 0019 only added an empty table, so the old code runs on them; the runbook's step 3
explains why migrations are never downgraded).

**H3 (read) The adoption is current** [tonight]: `… manage gdms adopt $HUEPC 836356 <Hickory's site id>` (read only toward GDMS: `site/list`,
`device/list`, `device/account/status`; nothing is sent to a phone). Expected: `matched` lists the seven phones (100-105 and 701), `unmatched` and
`no_longer_in_gdms` empty. Undo: none (records only). *(A phone added at a site that holds adopted phones joins their GDMS site, "Hickory United
EPC" (836356): it needs this record, which the 2026-12-13 adoption made.)*

**H4 (optional, Connor's go per command) The engine's one password-reading function** [tonight; no restart, no phone, one `create function`]. **Needed only
for the operator's conversion (`manage-phones`, stage 2 below: the old password must be read to be sealed for the undo) and for adding a second phone to a hand-built extension PhotonVox holds no password for and whose GDMS account is missing** (Hickory's ten extensions all have one, copied by hand with the engine's passwords, so the
demo does not need it). **A removal does not need it** (2026-12-18: its new password is written unconditionally, without reading the old one; 207's removal stopped on 2026-12-17 for want of it). It lets `photonvox_rw` read **one extension's** SIP password at a time, only in a domain listed
in `photonvox_managed_domain` (HUEPC, "adopted", once step 8's `gate-rw-scope` is applied); it does not grant the column. Proved on a scratch engine
with FusionPBX 5.5.12 and the live engine's roles (`engine/scratch/hfm.py up`: eight checks `ok`).

```bash
scp engine/live/gate-ext-password.sh engine/live/gate-ext-password.sql py:/tmp/
ssh py 'set -e; for f in gate-ext-password.sh gate-ext-password.sql; do pct push 600 /tmp/$f /root/photon-changes/$f --perms 0700; rm /tmp/$f; done
  pct exec 600 -- sha256sum /root/photon-changes/gate-ext-password.sh /root/photon-changes/gate-ext-password.sql'
sha256sum engine/live/gate-ext-password.sh engine/live/gate-ext-password.sql
ssh py 'pct exec 600 -- bash /root/photon-changes/gate-ext-password.sh check huepc.pbx-pa.photoninfra.xyz'
```
Expected: the same two sums; `photonvox_rw role: 1`, `the managed list: 1`, `the function: 0 (0 before apply)`. Then:
`ssh py 'pct exec 600 -- bash /root/photon-changes/gate-ext-password.sh apply huepc.pbx-pa.photoninfra.xyz'` → eight lines `ok`
(`the function is there, a security definer with a fixed search_path`; `only photonvox_rw may run it`; `and not photonvox_ro`; `the column itself is
still not readable by photonvox_rw`; `an extension of the managed domain: a password comes back (length only)`; `an extension that does not
exist: nothing`; `photonvox_ro may not run it`; `a domain PhotonVox does not manage: nothing`), no `FAIL`; `verify` repeats them read only.
Then `… manage drift $HUEPC` → all `[]`. Undo: `ssh py 'pct exec 600 -- bash /root/photon-changes/gate-ext-password.sh undo'` →
`removed: function 0`. Nothing is printed of any password, ever.

**What a removal and an add need on live-a, checked 2026-12-17** (read-only `select`s on CT 600 and the agent's env; nothing applied). The one thing missing for the 207 removal was H4; since 2026-12-18 a removal does not read the password at all, so it does not need it. Everything else:

| Needs | On live-a today | If it were missing |
|---|---|---|
| `photonvox_rw`: insert, update, delete on the nine tables (and delete on `v_domains`); select on each table's key and `domain_uuid`; select on `v_extensions` `extension`, `user_context`, `update_user`, `update_date` | all present (checked per table and column); **no** select on `v_extensions.password` (as gate-1c intends) | the publish would be refused by the database; the removal's password change says "The phone system's engine would not change extension N's password (not_allowed). Ask Photon to look at it; Remove it again after that." and leaves no rotation record (the conversion's own sentence is "the engine would not change the password (not_allowed)") |
| The restrictive insert/update/delete policies by `photonvox_managed_domain` | in place; HUEPC's domain is the one row (`adopted`) | a domain not on the list reads as "not there" (the removal says PhotonVox cannot find the extension) |
| `photonvox_extension_password` (H4) | **absent** (`pg_proc` has `photonvox_ten` only) | removal: **not needed** (the new password is written unconditionally); **needed** for the operator's `manage-phones`, and for an add that puts a phone on an existing extension PhotonVox holds no password for and GDMS has no account for (a new user's extension is held, so 207's add did not need it). Each says so plainly |
| vox-agent `cache/delete` | allowed (`VOX_AGENT_OPERATIONS=status,cache/delete,check,live,backup`, domain `huepc.pbx-pa.photoninfra.xyz`) | the password change would write and then fail at the cache clear; a retry finishes it |
| `photonvox_rw` select on `v_voicemail_messages` | **absent** (the dashboard's comment calls it step P2) | removing a user cannot count the box's messages, so it goes on and deletes the box, never the messages (by design: `enroll.voicemail_messages` answers None). 207's box holds none (checked as the database owner) |
| GDMS: `task/add` type 2, `task/list`, `device/list`, `device/delete` | seen working on the real GDMS (2026-12-17) | the removal's own sentences |
| GDMS: `sip/account/delete` | **not yet exercised on the real GDMS** (GDMS.md section 9, question 6): a refusal is recorded as `kept` and the card says what to do | no effect on the password, which is already changed |
| Migrations | `0022` (a phone's converted mark) is on `main` and not on production (`f8e4a90` has up to `0021`): the deploy runs `alembic upgrade head` as always; this fix adds none | |

**After the deploy, extension 207's half-done removal** (reset requested and checked, device deleted, credential not done; PhotonVox holds its password sealed): press **Remove** on the phone again. It writes the new password over whatever the engine holds (no function needed), deletes the GDMS account, and asks GDMS for no second reset and no second device delete (`retire.inherit`). Verify (read only): the card says the password was changed and the account deleted; `password_rotation` has one `forgotten` removal row for 207 with empty `old_sealed` and `new_sealed`; the engine's registration list no longer shows the old phone as 207. Never print a password.

**The order of a removal changed (2026-12-20, branch `fix/removal-reset-order`; no migration)**: the reset is asked for, the password changes at once, the reset is waited for (up to 5.5 minutes), and only then is the device deleted (docs/GDMS.md section 9). What to know at the deploy: (1) a removal **in flight** when the new API and worker start finishes by itself under the new order (its recorded steps are honoured; one that had already asked for the reset waits from the time it was asked; a lease of the old code lasts at most 10 minutes); restart the worker last; (2) a removal now takes up to about six minutes where it took one, which the Phones page says as it goes, so do not press Remove again while the card says "Removing: resetting the phone"; (3) a phone cannot be added for a user whose phone is still being removed (409 `phone_leaving`), and it can be again as soon as the removal has finished; (4) the API's request thread that starts a removal now stays busy for the wait: nothing else is held up (the worker carries on by itself if the API restarts mid-wait: within 5 minutes). Nothing else needs doing; no engine or GDMS setup.

**H5 The demo** [when Connor wants it; HUEPC's publish happens twice, seconds each; nobody at Hickory notices]:

1. vox.photonind.com → Hickory Church → **Phones → Add phones**. The site is Hickory's. Read the amber note: it names the church's address and says
   the phone must be there. Scan the boxed GRP2602G (or type its MAC and serial). Choose **A new user**, type a name (extension 109 is suggested,
   the next free), tick **I confirm this phone will be at …**, **Add**.
   (Or start on **Users → Add user**: fill the name and site, tick **Also set up a phone for them**, **Add user**. It puts the user on the phones itself, a minute or so, then opens Add phones with the user chosen; there is no Publish to press. If it says other changes are waiting, **Publish everything** or **Save only** is the person's call, not the demo's.)
2. The card says "Adding the user first…" (the publish, a few seconds), then **Added** (GDMS has the device and the account), then plug the phone
   into a network with internet: **Online** (GDMS sees it), then **Registered** (the phone system sees it), a minute or two.
3. Optional: call the new extension from a desk phone; call a desk phone from it. **Do not dial 911 from it** away from the church.
4. **Remove.** Unplug the phone. On its card click **Remove phone and user** and confirm (the button says what goes: the phone in GDMS, the user,
   their extension and voicemail box, their Grandstream account; the number is free again). The card says "Removing: resetting the phone, up to 5 minutes" (with the time so far, and "Its password is already changed." once it is true), then "Removed": the phone's device stays in Grandstream until the reset has finished or its five minutes have passed (an unplugged phone is waited for too), so the whole removal takes up to about six minutes. The result says "The phone was reset (GDMS confirmed)." only when Grandstream says so.
   If a card says "Removal stopped: …" press Remove again (either button: a removal that had already taken the user out of the phone system is finished with the user, so no
   Grandstream account or stored password is left behind): each step is recorded and the next try does what is left. A voicemail box with messages is refused **when you press the
   button**, before anything is deleted.
5. **Check nothing is left** (read only; each Connor's go on CT 600):
   - `… manage drift $HUEPC` → all `[]`.
   - `ssh py 'pct exec 600 -- runuser -u postgres -- psql -d fusionpbx -tAc "select (select count(*) from v_extensions e join v_domains d using (domain_uuid) where d.domain_name like '"'"'huepc.%'"'"' and e.extension = '"'"'109'"'"'), (select count(*) from v_voicemails v join v_domains d using (domain_uuid) where d.domain_name like '"'"'huepc.%'"'"' and v.voicemail_id = '"'"'109'"'"')"'` → `0|0`.
   - `… manage gdms adopt $HUEPC 836356 <site id>` → the same seven phones matched, `no_longer_in_gdms` empty (the demo phone is not listed: its device is
     deleted); `… manage gdms remove-phone $HUEPC <the demo MAC> --dry-run` → "this organization has no such phone".
   - Hickory's call history keeps the demo's calls (call records are history, never removed). A voicemail left for the demo extension would be
     refused at step 4 ("the box holds N message(s)"): have it played or deleted first (or remove the phone alone and ask Photon).
6. **A second phone for an existing user** (e.g. the pastor): Add phones → **A user** → the pastor → confirm → Add. The phone goes on the account
   GDMS already has for the extension; the desk phone is untouched. Its card says Registered only when GDMS says its own line is Up. **Remove**
   (not "and user": the extension was there before) deletes only this phone, **and the phone keeps the extension's password in its memory**: it can still sign in as the pastor
   from anywhere, ring with the pastor's calls, and a 911 call from it sends the extension's emergency number and the church's address. So **unplug it and factory reset it
   before it leaves the church** (the Remove confirmation says the same). For the demo prefer **step 1's new user** (Remove phone and user ends the extension and its password
   with it); use this step only for a phone that will stay at the church. A user whose phone is the Elevator's (or any safety line: an analog adapter, or a name like Elevator,
   alarm, fire) cannot be chosen: a second phone would take the adapter's place on the phone system (FreeSWITCH keeps one registration per extension), so the screen greys it out.
   A user with an emergency number of their own (an elevator, a second line) shows that number's address in the confirmation, not the site's; one whose number's address
   PhotonVox cannot name is greyed out too.

7. **Call handling: "if they don't answer"** (wave 2, `callrules/w2`; the screens of `docs/CALL-HANDLING-PLAN.md`; **needs the API and web of that branch deployed, no migration of its own beyond wave 1's 0021**). Do this on the `demo` organization first, never on Hickory in front of people:
   1. **Call flows → Shared mailboxes → Add**: name it "Office voicemail", an email address that is read. Call flows saves it; nothing goes to the phones yet. (The note "Nobody is emailed ..." appears in step 2, under **If they don't answer**, once the box is chosen, when it has no email address.)
   2. **Users → Edit Pat**: under **When someone calls**, **Ring for → A number of seconds → 20**; **If they don't answer → A shared voicemail box → Office voicemail**. Read the sentence under the fields aloud: "Calls ring here for 20 seconds, then go to the Office voicemail." (it is the API's, made by the same resolution the phones are built from; it changes as each choice is made). **Save**: the dialog says it is putting the change on the phones, then "The change to Pat is on the phones" with its test calls (a minute or so; there is no Publish to press). If it asks about other waiting changes, **Publish everything** or **Save only** is the person's call, not the demo's.
   3. **Call Pat's extension from another phone and do not answer.** After 20 seconds the call goes to the Office voicemail (leave a message if you like). **Do not call 911 or 933 from anything**; they never take these settings.
   4. **Whole organization**: **Call flows → When nobody answers**: choose a ring time and where calls go for everyone with no setting of their own (the card lists the people who have their own, and the safety lines that never follow it: the Elevator). **Save and put on the phones**. Pat keeps her own. On a phone system taken over in place the card first lists the phones whose hand-set ring time or forward it would write over, and asks you to tick that you agree; on the `demo` organization there is none.
   5. **Undo**: Edit Pat, set both back to the first choice ("Organization: ..." or "Their voicemail (standard)"), **Save**; on Call flows set the card back to the standard and **Save and put on the phones**. After either, the extensions are as they were (proved on a scratch engine, `docs/ENGINE.md` "Call handling, wave 1", proof 10).
   6. **Hickory**: the first publish after wave 1 writes nothing for Hickory (a document with no call setting compiles to what it always did). Do not set an organization default on Hickory before the Elevator (701) has been opened with Edit and **Keep 120 seconds** pressed (a safety line named for what it is never follows the organization or a site anyway; the button stores its own 120 on the person so it can't change by accident), and before the HT801's line, if it has another name, is named for what it is or has its own setting.
   What the demo shows and does not: a phone that is unplugged but still registered follows "no answer" until its registration lapses (docs/ENGINE.md proof 5); ring groups use the group's own time, not a member's; voicemail to email and transcription are a separate design (decision 10), so the box's email is whatever it already was.

The operator's way for any of it: `… manage gdms remove-phone $HUEPC <MAC> [--with-user] [--dry-run] [--reset-timeout <s>] [--no-wait]` prints the plan (what it would delete, what it
refuses and why, in the order it runs: the reset asked for, the password changed, the reset waited for, then the device deleted) and, without `--dry-run`, does exactly what the button does, waiting for the publish and for the reset (up to 330 s; `--no-wait` does not wait out an offline phone).
`… manage gdms reset-probe $HUEPC <MAC> [--dry-run]` is the rehearsal's control (docs/GDMS.md section 9): it resets one spare phone PhotonVox enrolled **with its device kept** and prints the statuses GDMS showed.

**Phones you take with you:** the add screen asks, for every phone, "I confirm this phone will be at <the address shown>"; that tick belongs to the site, phone, user and address on the
screen at that moment and is gone when any of them changes. A phone that is at another address sends the church's address on a 911 call; if the demo phone must be powered anywhere
else while it is enrolled, use a demo site with its own validated address instead (Platform → 911).

**What stage 1 does not do:** it leaves the seven adopted phones and ten extensions exactly as they are (every row, every GDMS account and device).
Taking over their passwords is stage 2, below ("Hickory fully managed, stage 2"), per extension, only on Connor's go.

## Hickory fully managed, stage 2: taking over the SIP passwords of Hickory's ten extensions, one at a time (written 2026-12-13; NOT run by 2026-12-22, nothing converted). Connor's go per extension.

Stage 2 makes an existing, hand-built extension **managed**: PhotonVox changes its SIP password itself (the engine's, then GDMS's), the phone re-registers with it, and the phone is no longer
"adopted", so remove, reassign and replace work on it through the normal flow. **It is the one step in this whole feature that changes what a live phone holds**, so it is: an operator command
(`manage gdms manage-phones`), never automatic; **one extension per run, one at a time**; refused unless the operator says someone is on site with another line (`--other-line-ready`, below); refused while a call is on the extension; refused for the Elevator (the HT801, 701) unless `--elevator` is
given; with a dry run that shows exactly what would change; verified and, when the phone does not come back, restored by itself; undoable. Design and the reason for the order: docs/ENGINE.md,
"Hickory fully managed", stage 2; the checks and the states: `api/app/phones/convert.py`. **Nothing was proved against the real GDMS** (see "What is unproven" there): the first extension is the proof, and
the command is built to find out safely.

### The Hickory evenings, in order (December audit 2026-12-22, VOX-B-4). NOT run. Where anything else in this file says another order, this one holds

**One phone on the first evening. The others at least a day later, one at a time, the main office (100) last. Never the elevator (701).** The change was never
tried on the real Grandstream service, so the first phone is the test. While a phone changes over it stays registered and rings, but **a call from it is refused, 911 included**:
about 15 seconds if it works, up to 3 minutes if it doesn't (then the old password is put back by itself).

| | First evening (about 45 minutes) | Second evening |
|---|---|---|
| Which | one of 101 to 105: a phone nobody waits on | the rest of 101 to 105, one run each, then 100 |
| When | a weekday after the office closed; never Saturday night or Sunday morning | the same, at least a day later, and only if the first phone was registered all that time |
| Who is at the church | someone with a **cell phone** (911 goes through that one meanwhile), who can see the desk phone and unplug it | the same |

Not on either evening: the FreeSWITCH upgrade (`docs/ENGINE-UPGRADE.md`) or any other change. If a phone misbehaves, nobody could say why.

**Days before.** Connor: the date, who is there, and yes to the password function (H4). Hickory's admins are told: **Remove on a changed-over phone resets it and can't be
undone**; it then has to be set up as a new phone. The card "if the desk phone is dead, dial 911 from a cell phone" is up (`docs/911-SECOND-WAY-OUT.md`, 3).

**The first evening, before the phone** (every command on CT 600 with Connor's go; `CT600() { ssh py "pct exec 600 -- bash -c $(printf %q "$1")"; }`, `HN` the engine's own hostname):
1. **A fresh sealed backup**, copied off the engine (P9 above). No backup, no evening.
2. **The protective settings.** Two of the audit's three have been on since 2026-12-22 (text messages, DTDs): look with `python3 /root/photon-changes/chat-off-kit/textprobe.py`, chat OFF on every
   profile. The third (`rtp_secure_media_inbound=false`) **stays off**: on staging it refused desk
   phones that offer encrypted sound only (`docs/ENGINE-UPGRADE.md`, 1c).
3. **The church's public address on the guard's list.** FusionPBX's event guard blocks an address after one failed sign-in, unless a phone there is signed in at that moment or the address is on
   an access list. The church's phones share one address: one phone left with an old password could cut off all of them, 911 included. The list is one that no SIP profile uses, **never
   `providers`** (that one skips the password).
   ```bash
   CT600 'fs_cli -x "show registrations as json"' | python3 -c 'import collections, json, sys; print(collections.Counter(r["network_ip"] for r in json.load(sys.stdin).get("rows", []) if "huepc" in r["realm"]))'
   CT600 "bash /root/photon-changes/site-allow.sh check"                                        # read only: the list, that no profile applies it, nothing blocked
   CT600 "bash /root/photon-changes/site-allow.sh add <that address> 'Hickory Church' --target $HN"
   ```
   More than one address in the first line, or a private one: stop and find out how the church is connected.
4. **H4, the password function** ("Before the first one", below), then `manage drift $HUEPC` all empty.
5. **S1, the dry run** for the chosen extension: thirteen checks `ok`.

**The phone:** S2, one extension. Then, **after every phone**, before the next one or before anyone leaves:
- its line is lit; a call **to** it and a call **from** it, to an ordinary number, both with sound;
- the voicemail key reaches `*97` (the Grandstream edit may drop it: `~/keys/gdms-tools/set_vm.py N`);
- `CT600 "bash /root/photon-changes/site-allow.sh check"`: the church's address **is not blocked**. If it says `IS BLOCKED`, run the line it prints, then look for the phone with the wrong password;
- `manage drift $HUEPC` all empty, and all seven phones still registered.
- A **933** test once HTC has confirmed that 933 works, never before. **Never 911, 9911, 988 or an N11 code.**

**A phone that did not come back:** the command puts the old password back and says `restored`; read its table below. Then the guard first (`site-allow.sh check`), then unplug the phone and plug it in
again. If it is still dark, `--undo`, and the evening ends there. The other phones are not touched by any of this.

**The day after:** the phone was registered all night (Phones page, or `show registrations`), and it survived one restart (unplug it once). Only then the second evening. `--finalize` after a few days.

**Before the first one:**

- Stage 1 is deployed (H2 above; that deploy already ran migration **0019**, one new table, system only, and put the command on the server). H4 **is required now**: the engine's one password-reading function (`gate-ext-password.sh apply`), because
  the old password must be read to be sealed for the undo. Without it the dry run says so ("the engine would not say: is gate-ext-password.sh applied?") and nothing is changed.
- vox-agent on CT 600 allows `status`, `cache/delete`, `check` and `live` (P6: `'operations': ['cache/delete', 'check', 'live', 'status']`): the rotation clears the extension's directory cache entry and
  reads who is registered and who is on a call.
- GDMS connected (step 6) and HUEPC's phones adopted (H3): the rotation needs the phone's record, its account in GDMS, and its status.
- **A quiet hour** (a weekday evening after the office closed; never Saturday night or Sunday morning), someone who can see the phone's screen and, for the first one, **someone who can power-cycle it**.
  **Someone on site with another line to call 911 with** (a mobile): for the seconds the rotation takes, **a call placed from the phone being converted is refused, 911 included** (see S2). Never run it
  at a time when 911 from that phone could matter (someone alone in the building with only that phone). **Run it in `tmux`** (or `screen`) on the runner: a dropped SSH connection is caught and
  the old password put back before the command ends, but a session that survives is better than a restore. Choose
  the first extension for what a mistake costs: a desk phone nobody is waiting on, not the main office line, not 701. The others come on a later evening, **one per run, and look at the phone each time** (the order: "The Hickory evenings", above).

**S1 (read) The dry run** for extension `N`:
`… manage gdms manage-phones $HUEPC --extension N --dry-run`
Expected: `"refused": null`, `checks` thirteen entries all `"ok": true` (the phone system was taken over; the extension is a user; hand-built; not a safety phone; exactly one adopted phone; GDMS has its account; the
phone is online in GDMS; the engine's password can be read (it says how many characters, never the password); vox-agent answers; nobody is on a call; the phone is registered now; no publish queued; no other
rotation under way), and `would`: six lines (make and seal a new password; **the engine first**, and what that costs while it lasts: a call placed from the phone is refused; then GDMS's account; wait up to 180 s for
the phone to come back; if it does not, read the engine and put the old password back; if it does, record it as PhotonVox's). Any `"ok": false` is the reason; nothing was changed. Undo: none (read only).

**S2 Apply** [quiet hour, one extension]: `… manage gdms manage-phones $HUEPC --extension N --apply --other-line-ready` (exit status 0 only if it ended `done`; `--wait 180` is the default and the command
runs at most one look past it, about half a minute when GDMS is slow; add `--reboot` if the dry run or an earlier try showed GDMS does not push an edit until the phone restarts: it asks GDMS for one reboot of that phone, halfway).
**`--other-line-ready` says that someone is on site with another line to call 911 with.** Without it the command refuses before changing anything (`refused`, `changed_nothing`). Why: from the engine's change until the phone has
applied GDMS's push (15 s in the proof; up to the bound, plus the restore if the phone never comes), **the engine holds a password the phone does not**. The phone **stays registered and still rings** (a call to it
is answered), **but a call placed from it is refused** (proved on the scratch engine: an internal call and 911 placed with the old password are refused, the same call with the engine's password goes through).
What happens, in order: the new password is made and sealed with the old one; **the engine's password is changed** (that row only, locked for the compare and the write) and its cache entry cleared (the phone stays registered, and cannot call out until it applies); **GDMS's account is edited**
(its name kept), which GDMS pushes to the phone; the command looks every 5 seconds until GDMS says the phone is online and synchronized, its line 1 is Up, **and the engine has seen the phone register again**.
Expected on success: `"state": "done"`, `"steps": ["engine_changed", "gdms_changed", "verified"]`, `"verification"` with `"back": true` and `"fresh_registration": true` and `"seconds"` (how long it took; the
phone may flicker for a few seconds while it re-registers), exit 0. Then **look at the phone**: its line has a green light; make a call to and from it.
Then, read only: `… manage drift $HUEPC` → all six lists `[]` (`changed`, `missing`, `extra`, `hand_built_changed`, `standard_changed`, `outside_changed`; the password column is invisible to it, as it should be); `… manage gdms adopt $HUEPC 836356 <site id>` now lists that phone among `unmatched`
("already taken over by PhotonVox (converted …)"; before 2026-12-17 "already a phone PhotonVox added, or another organization's"): expected, it is no longer adopted. Nothing in the output is a password.

**If it does not end `done`** (nothing is ever left half done silently):

| `state` | Meaning | What to do |
|---|---|---|
| `refused` | A check said no; **nothing was changed** (`changed_nothing`). `refused.what` says which | Fix it (a call in progress: wait; the phone offline: plug it in; the function missing: H4) and run again |
| `restored` (exit 1) | The phone did not come back within the bound, a step failed after the engine changed, or the command was interrupted (`interrupted`: SIGHUP, SIGTERM or Ctrl-C): **the engine was read first, and the old password was put back, GDMS then the engine** (never over a password someone else set). `verification` shows what was seen while the phone was waited for (online? synchronized? registered? fresh?). **`restore_verification` and `phone_registered` are a second look, after the put back**: online in GDMS, line 1 Up, and a registration on the engine. `phone_registered: false` means the phone was **not** seen: look at it. When the registration seen was the one already there (no new one), `note` says so: if the phone had taken the new password it would fail to register when that one lapses, so look at its line again after that. (`phone_registered: null` and `interrupted`: the process was being taken down and did not look.) Both sealed passwords are cleared | The phone kept its registration the whole time (unless `phone_registered` says otherwise). Look at what was missing: `synchronized: false` means GDMS did not push the edit: try again with `--reboot` (the phone restarts once) or a longer `--wait`; `registrations: 0` or `fresh_registration: false` with the rest true means the phone took the configuration but did not register again: look at its screen |
| `applying` (exit 1) | **Stopped part way**: the command was killed outright (SIGKILL, power), or **a step of the put back could not be done** (`error` says which side holds which password: GDMS did not answer; the engine could not be read; **the engine holds a password that is neither of the two (someone changed it in FusionPBX): nothing was put back and GDMS was not told the old one**; the engine would not take the old password back after GDMS was told it), `steps` what is done | Read `error`. If someone changed the extension in FusionPBX, put it right (or leave their password and decide), then `--undo`. Otherwise run `--apply` again to continue (it reads what is there and does what is left, with the same new password; it does not ask for `--other-line-ready` again, the window is already open) or `--undo` to put the old password back. Until one of them has run, the extension may be in a state where the phone cannot call out: do not leave it |

**S3 Undo** [any time after a `done`, until `--finalize`]: `… manage gdms manage-phones $HUEPC --extension N --undo` → GDMS's account and the engine's password are the old ones again, the phone registers with it, it is
adopted again, PhotonVox's record of the new password is gone: `"state": "restored"`, `"verification"` `"back": true`, `"phone_registered": true` (exit 0; **exit 1 when the phone was not seen registered again**: look at it). The old password is exactly the one that was there (it was sealed before anything was written); once it is back, no sealed copy of either password is kept. Undo while the phone is on the new password also has a short window in which a call from it is refused (GDMS is told first, then the engine): the same precaution applies.

**S4 Finalize** [after a few days of the phone working, optional]: `… manage gdms manage-phones $HUEPC --extension N --finalize` → `"state": "forgotten"`: the old password is forgotten; the new one is the
extension's own; `--undo` then has nothing to put back (it says so).

**What stage 2 changes for Hickory, and what it does not:** per converted extension: its SIP password (a 24-character one PhotonVox keeps sealed, like every password it makes) in the engine and in GDMS; the phone
re-registers once. It changes no dial plan, number, voicemail box, PIN or other extension, and it leaves every table of the engine as it was except that one password (proved on a copy: 1 row of 120 tables
differs, that column). **The Elevator** (701, an HT801): do not convert it as part of the demo. If Connor decides to, run the dry run with `--elevator`, in a quiet hour with someone at the elevator's phone,
and keep `--undo` ready.

### Converting one Hickory phone so staff can manage it (2026-12-17, branch `hickory/normal-tenant`; NOT run by 2026-12-22). Connor's go per command.

Why: every adopted phone shows "This phone was set up before PhotonVox took over. Photon needs to take it over once before it can be changed here. Ask Photon." A phone converted by the steps below is PhotonVox's own: Phones > Remove
resets it and changes the extension's password, and it shows no "Not taken over yet" badge (docs/GDMS.md section 4c, docs/ENGINE.md "Stage 2, result"). **Deploying this branch converts nothing**: migration **0022**
adds one nullable column (`phone.converted_at`, empty for every phone); no command runs on deploy.

**What Hickory looks like when all of it is done, so nobody is surprised.** Convert the six desk phones (extensions 100 to 105, **including the main office phone 100**, one run each, 100 last) and the Phones page shows them
as any tenant's: no badge, Remove works. Three things stay by design, and the tenant is not "completely normal" until Connor decides otherwise: **the Elevator (701, the HT801)** stays "Photon staff only" for good, even if converted
with `--elevator` (a mistaken Remove would silence the emergency line), and so does every analog adapter; **the three extensions with no phone in GDMS** cannot be converted by `manage-phones` (it needs exactly one adopted phone),
so Users still refuses to remove them ("set up by hand ... Ask Photon") until a separate operator step is built; and "Where calls ring" and app pairing stay off on this phone system (docs/ENGINE.md "Stage 2, result").

**Before the deploy of this branch (read only, on the production database, nothing to change): is any phone already converted?** Code before this branch cleared `adopted` on a conversion and recorded no mark, and 0022 does not backfill
(a phone without the mark cannot be re-adopted by `--undo`, and a converted Elevator would not be locked on the page). The answer should be **no rows**:
`DB "select p.mac, p.extension, p.state from phone p where not p.adopted and p.state <> 'removed' and exists (select 1 from password_rotation r where r.purpose = 'takeover' and r.state in ('applying', 'done', 'forgotten') and r.phones ? p.mac)"`
(the `DB` helper of the production section; `phones` is a JSON list of MACs). Rows: **stop and tell Connor**; the fix is one reviewed `update phone set converted_at = now() where mac in (...)`, not a guess. The same query after the deploy
must still answer no rows except for phones converted by this branch's `manage-phones` (they carry the mark, so add `and p.converted_at is null`: then it must be empty).

**Before the first one** (everything under "Before the first one" above, and):

1. **The engine function on CT 600 (H4)**, needed because the old password must be read to be sealed for the undo. (A removal never needs it: it writes its new password without reading the old one.) Each command needs Connor's approval: copy
   `engine/live/gate-ext-password.sh` and `.sql` to `py:/tmp`, push them to CT 600 `/root/photon-changes` (mode 0700), compare `sha256sum` with the local files, then `pct exec 600 -- bash /root/photon-changes/gate-ext-password.sh check huepc.pbx-pa.photoninfra.xyz`
   (expect role 1, managed list 1, function 0), then `... apply ...` (eight `ok` lines, no FAIL), then `manage drift $HUEPC` (all empty). Undo: `gate-ext-password.sh undo`. It is one `create function` in one transaction: no restart, no phone touched.
2. The deploy of this branch (migration 0022 through the usual steps) so the page knows the mark, then `manage gdms adopt $HUEPC 836356 <site id>` read only: all seven phones matched.
3. A quiet window (a weekday evening after the office closes), the phone's screen visible to someone on site, and someone on site with **another line (a mobile) to call 911 with**. Run in `tmux`. Pick a desk phone nobody is waiting on for the first one
   (101 to 105); the rest at least a day later, one per run, 100 last, 701 never ("The Hickory evenings, in order", above: it also puts the church's address on the guard's list first).

**What the phone does**: the line blips for about 5 seconds (up to the bound, 180 s, if the phone is slow to apply the push): it stays registered and still rings, but a call placed **from** it (911 included) is refused until it applies the new
password. The phone is **not reset** by the conversion. If it does not come back, the old password is put back by itself and the command exits 1.

**Steps**, one extension per run:
`manage gdms manage-phones $HUEPC --extension N --dry-run` (thirteen checks `ok`), then `... --extension N --apply --other-line-ready` (exit 0 only if `done`).
**What to check**: the phone's line is lit; call to and from it; `manage drift $HUEPC` all six lists empty; Phones page: the phone has **no badge and a Remove button**, its row shows "Remove" and not the sentence; its user's Remove on Users
says "Remove the phone first". Also check the voicemail key on the phone (GDMS's account edit might drop the `*97` access number set by hand: fix with `~/keys/gdms-tools set_vm.py N`).
**Undo** (any time before the phone is removed or `--finalize`): `... --extension N --undo` puts the old password back everywhere, the phone adopted again, the mark cleared. **Finalize** after a few days: `--finalize`.
**A removal ends the undo**: Remove on a converted phone resets it, changes the extension's password, deletes its GDMS account and closes the conversion (`--undo` then says "nothing"). Say so to staff before the first Remove, and that the
phone must be set up again (a new Add phones) if it is wanted back. (A removal that fails part way puts the phone back to "ready", so Remove can be pressed again; there is no separate "Try again" for a converted phone that has not failed.)
**The Elevator** (701): `--elevator` is the operator's choice and the web never removes it. The operator's own `gdms remove-phone` refuses it too unless `--elevator` is given (it then deletes the device in GDMS and nothing else: no reset, no new password).
Rollback of the deploy: the column is harmless; a fix-forward, as for any deploy past a migration.

## Proposed for GATE A1a: the PhotonVox app on live-a (written 2026-12-12 by A1's P12; RUN 2026-12-20 and 21). Connor's go per command.

**State on 2026-12-22:** A0 and A2 to A8 are done, with agent 0.6.0 and the public name **`live-a.gw.photonind.com`** (not the one proposed below); A1 was
skipped, nothing listened. Calls work both ways, in the browser and on Android. The relay-only calls of A9 are not in our notes: make them at the next visit.
What is installed: `docs/LIVE-A.md`. The text below is as it was written before.

GATE A1a puts the app's calling on the live engine (CT 600, 10.10.0.21): the `apps` profile, coturn, vox-gateway and the agent's gateway
secret (A1-PLAN §16). It changes nothing for HUEPC: HUEPC was taken over in place, so its lines are never app lines (D11); the first app line
is a PhotonVox-built one (Step 4's demo organization, or the next customer). Staging (CT 610) has run all of it since L1 (ENGINE.md, "A1 on
staging"), with one thing it cannot show: **CT 600 is behind the colo's NAT** (FreeSWITCH's autonat) and staging is not, so TURN behind NAT
is designed here but **unproven**; step A9's relay-only calls prove it before anyone but the proof's own devices enrolls.

The proposal files (each runs on CT 600 from `/root/photon-changes`, or from the runner over ssh as on staging; engine/tests/test_a1_live.py
runs them against a fake engine made to look like CT 600):

| File | What |
|---|---|
| `engine/live/a1-check.sh` | Read only, before and after each step: versions, the ports A1 takes free, profiles and media addresses, the domain dial string equal to staging's (app only's dial string was made from it), Opus, the firewall's anchor and `-i lo`, 127.0.0.1 in no event-guard chain or fail2ban ban, the RTP range clear of coturn's relay ports, registrations from the public address (0 expected), coturn's nat lines once it is set up behind NAT, snmpd, memory and load |
| `engine/live/a1-firewall.sh` | `check`, `apply [<public ip>]`, `undo`: 8782 from 10.2.1.5 on wg-mgmt; 8443, 3478, 5349 and UDP 3478 from anywhere; the relay drop line; with the public address, the two nat lines `photonvox-a1-turn-local` (coturn's relay traffic for the public address kept on the host, nothing else); live and in rules.v4, after vox-agent's 8781 accept, before `-i lo -j ACCEPT`. Once coturn is set up behind NAT, `apply` refuses any address but coturn's `external-ip`; `undo` gives back rules.v4 as it was |
| `engine/live/apps-profile.sh` | `check`, `apply`, `verify`, `undo`: staging's script run on the engine itself with the production render (candidate ACL `wan.auto`); never a FreeSWITCH restart (it stops and prints the window's commands) |
| `engine/live/coturn-live.conf` | For review: exactly what `engine/coturn/install.sh … --external-ip <public ip>` writes (the installer runs, not this file) |
| `engine/live/vox-gateway-live.env` | The gateway's settings; its own `-check` refuses it until every `<…>` is filled in: live-a's instance id, and the public name in the names and in the STUN and TURN URLs |
| `engine/live/vox-gateway-live.conf` | A drop-in: the gateway yields CPU and I/O to FreeSWITCH |

**First, Connor's** (A1-PLAN §17):
- **The public name** (§17 #3): proposed `live-a.gw.photoninfra.xyz`, an A record to CT 600's public address, its certificate by ACME through
  DNS (one for the gateway, which coturn's TLS may share). Fill it into a copy of `engine/live/vox-gateway-live.env` with live-a's
  instance id.
- **The colo router** (§17 #5): forward TCP 8443, UDP and TCP 3478, and TCP 5349 to 10.10.0.21. No relay-port forward is needed: coturn's
  only peer is FreeSWITCH on the same host, and the nat lines keep both on it.
- **TURN over TLS on 443** (§17 #4): until decided, TURN over TLS stays on 5349.
- **mgmtnet** (§17 #6): a grant for vox-api to tcp/8782 on live-a (a new group for vox-api's pushes, or `console`'s widened); the iptables
  half is `a1-firewall.sh`'s.
- **ssh for the installers:** `engine/coturn/install.sh`, `gateway/install.sh` and `agent/install.sh` reach an engine as `root@<engine>`
  with a key. For CT 600 that means a key Connor authorizes for root@10.10.0.21, reached from the runner through py (`Host 10.10.0.21`
  with `ProxyJump py` in `~/.ssh/config`). Without one, each installer's remote part would have to be run through `pct exec` by hand.
- The decisions in §17 that gate customers (not this install): #9 browser 911 before A4, #10 the spend breaker, #11-14, #19-21.

Every command below runs from the runner in `~/projects/photonvox` on the commit to install, in the order of A1-PLAN §16. `CT600` is the
shell function `CT600() { ssh py "pct exec 600 -- bash -c '$1'"; }`; a **[window]** step changes what HUEPC's engine serves (a weekday
evening after Hickory's office closes), a **[read]** step changes nothing. **HUEPC's test calls** end every window step that touches the
engine (A1, A2, A3, A5, A6), before the next one starts, so a break shows at the step that caused it: inbound to each of HUEPC's numbers
and one outbound call (Connor, from a desk phone), and `manage drift <Hickory Church>` all `[]`. A step whose calls fail is undone before
anything else; 933 is called once, at the end (A9), where the carrier supports it.

**A0. [read] The files onto CT 600, then the checks.**

```bash
scp engine/live/a1-check.sh engine/live/a1-firewall.sh engine/live/apps-profile.sh engine/apps_profile.py engine/apps-profile.sql.tmpl py:/tmp/
ssh py 'set -e; for f in a1-check.sh a1-firewall.sh apps-profile.sh apps_profile.py apps-profile.sql.tmpl; do
  pct push 600 /tmp/$f /root/photon-changes/$f --perms 0700; rm /tmp/$f; done; pct exec 600 -- sha256sum /root/photon-changes/a1-*.sh /root/photon-changes/apps*'
sha256sum engine/live/a1-check.sh engine/live/a1-firewall.sh engine/live/apps-profile.sh engine/apps_profile.py engine/apps-profile.sql.tmpl
CT600 'bash /root/photon-changes/a1-check.sh'
CT600 'bash /root/photon-changes/a1-firewall.sh check'
CT600 'cd /root/photon-changes && bash apps-profile.sh check'
```
Expected: the same sums; `a1-check.sh`: FreeSWITCH 1.11.1 and FusionPBX 5.5.12, "all free" for A1's ports, internal/external/htc and their
IPv6 twins running, internal's EXT-RTP-IP the public address, "ok the domain dial string is FusionPBX 5.5.12's default", the agent's 8781
accept before `-i lo`, 127.0.0.1 in no chain and banned in no jail, "clear of the relay ports", the snmpd lines, memory; `apps-profile.sh
check`: the render's diff against internal (every `apply-*` ACL removed, `apply-candidate-acl = wan.auto` added, `ext-sip-ip` changed to
127.0.0.1, `confirm-blind-transfer` added) and "ports 5190 and 5191: free". **Stop** on anything else (a dial string that differs, a port in
use, 127.0.0.1 held by the guard, an `internal` holding settings whose names look secret: the render refuses to copy them blind). Undo: none.

**A1. [window] snmpd on 127.0.0.1** (A1-PLAN §16; FusionPBX's installer leaves community `public` on every address, and only iptables
keeps it in). Read first: `a1-check.sh`'s snmpd lines, and whether anything polls CT 600 by SNMP (PhotonConsole's SNMP monitors reach it
over mgmtnet only if an iptables line lets them; `CT600 'iptables -S INPUT | grep -c -- "--dport 161"'` → 0 means nothing can). Then:
`CT600 'cp -p /etc/snmp/snmpd.conf /etc/snmp/snmpd.conf.bak-a1-20261212 && sed -i -E "s/^[[:space:]]*agent[Aa]ddress.*/agentaddress udp:127.0.0.1:161/" /etc/snmp/snmpd.conf && { grep -qE "^agentaddress udp:127.0.0.1:161$" /etc/snmp/snmpd.conf || echo "agentaddress udp:127.0.0.1:161" >> /etc/snmp/snmpd.conf; } && systemctl restart snmpd && ss -H -lnup | grep ":161 "'`
Expected: snmpd on 127.0.0.1:161 only. Then HUEPC's test calls. Undo: `CT600 'cp -p /etc/snmp/snmpd.conf.bak-a1-20261212 /etc/snmp/snmpd.conf && systemctl restart snmpd'`.
(CT 610 has the same snmpd; binding it is the lead's staging step, GATE-A1.md §4.)

**A2. The firewall lines, with the relay drop line and the nat lines** [window; no restart; HUEPC's traffic is not matched by any of them:
the INPUT lines accept only ports A1 takes, the drop line only coturn's relay ports over `lo`, and the nat lines only UDP from coturn's
relay ports, or from FreeSWITCH's RTP range to them; `a1-check.sh` counts registrations from the public address first, 0 expected]:
`CT600 'bash /root/photon-changes/a1-firewall.sh apply <public ip>'`
Expected: "rules.v4: rewritten (backup …)", "live: 7 line(s) inserted", then `check`: five lines "live, saved" right after the 8781 accept,
two "nat, live" and two "nat, saved" lines, "relay drop line: live, before '-A INPUT -i lo -j ACCEPT'", "coturn: no external-ip" (not
installed yet). Then `a1-check.sh` again, and HUEPC's test calls. Always give the public address from here on: once coturn is installed
with it (A3), `apply` without it, or with another, is refused (it would take away the nat lines coturn needs). Undo:
`CT600 'bash /root/photon-changes/a1-firewall.sh undo'` (refused while coturn runs: A3's undo first); rules.v4 is then the file before A2
(the `*nat` table A2 made goes with its last line).

**A3. coturn** [window; a package install with its start held back, then one new service]. The certificate for the public name first, by
hand: `/etc/coturn/tls/turn.crt` and `turn.key` on CT 600 (root, the key 0640 root:turnserver once the package made the group; the installer
sets it). Then:
`engine/coturn/install.sh root@10.10.0.21 <key> 10.10.0.21 10.10.0.21 --external-ip <public ip>`
(it makes `~/.config/photonvox/turn-10.10.0.21.secret` once and never prints it). Expected: "coturn installed (not started …)", the
configuration written (peers 10.10.0.21 and the public address; `external-ip=<public ip>/10.10.0.21`), "ok coturn is active", "ok coturn
listens on 10.10.0.21 only", "ok use-auth-secret". It stops before installing anything if A2's lines (the drop line and both nat lines
for this address) are not live and saved. Compare `/etc/turnserver.conf` with `engine/live/coturn-live.conf` (secret line aside); then
`a1-firewall.sh check` says "coturn behind NAT (external-ip=<public ip> …): 2 of its 2 nat lines live and saved". Then HUEPC's test calls.
Undo: `CT600 'systemctl disable --now coturn'`, then
`CT600 'apt-mark unhold coturn && apt-get purge -y coturn && rm -rf /etc/coturn /etc/vox-gateway/credentials/turn-secret'` (only before A4).

**A4. vox-gateway with an empty registry** (A1-PLAN §16 step 2; a build from P6c or later: it hangs up a park's transferor that the profile's
`confirm-blind-transfer` keeps) [window; a new service, nothing calls it yet]. Its certificate first: `/etc/vox-gateway/credentials/tls.crt`
and `tls.key` (root, 0600, the folder 0700). Then:

```bash
gateway/scripts/build.sh                                  # prints the SHA-256; the same commit gives the same bytes
cp engine/live/vox-gateway-live.env ~/.config/photonvox/vox-gateway-live-a.env       # fill in every <…>: the instance id, the public name (5 places); no secret
gateway/install.sh root@10.10.0.21 <key> --env ~/.config/photonvox/vox-gateway-live-a.env --now
scp engine/live/vox-gateway-live.conf py:/tmp/ && ssh py 'pct exec 600 -- mkdir -p /etc/systemd/system/vox-gateway.service.d &&
  pct push 600 /tmp/vox-gateway-live.conf /etc/systemd/system/vox-gateway.service.d/live.conf --perms 0644 && rm /tmp/vox-gateway-live.conf &&
  pct exec 600 -- systemctl daemon-reload && pct exec 600 -- systemctl restart vox-gateway && pct exec 600 -- systemctl is-active vox-gateway'
CT600 'curl -s http://10.10.0.21:8782/healthz; echo; curl -s http://10.10.0.21:8782/readyz; echo; ss -H -lntp | grep vox-gateway'
```
The installer refuses the file until every placeholder is filled, the public name in the STUN and TURN URLs too (the gateway's own
`-check`, run on the runner first). The TURN servers are in the settings from here on; devices get them from A8 on, and A9 proves them
before anyone but the proof's devices enrolls. It makes the gateway secret
(`gateway-10.10.0.21.secret`) and the agent's gateway secret (`agent-gateway-10.10.0.21.secret`) on the runner if they are not there,
keeps coturn's `turn-secret`, and never prints one. Expected: `active`; `{"status":"up","version":"<the commit>"}`, `ready`; listening on
10.10.0.21:8443 and 10.10.0.21:8782 only. Its log has `fs_unreachable` until A6 (no `apps` profile yet): expected. Undo:
`CT600 'systemctl disable --now vox-gateway; rm -rf /opt/vox-gateway /etc/systemd/system/vox-gateway.service /etc/systemd/system/vox-gateway.service.d /etc/vox-gateway.env; systemctl daemon-reload'`
(the credentials folder stays for coturn's `turn-secret`).

**A5. Opus, live and persisted** [window; loading a module drops nothing]. When `a1-check.sh` says mod_opus is not loaded or `show codec`
lacks OPUS, what `engine/staging/webrtc.sh apply` did on staging, by hand: the `v_modules` row for mod_opus enabled
(`update v_modules set module_enabled = 'true' where module_name = 'mod_opus'`), `<load module="mod_opus"/>` in
`/etc/freeswitch/autoload_configs/modules.conf.xml` (a `.bak-a1-<ts>` copy first), then `fs_cli -x 'load mod_opus'`. Expected:
`module_exists mod_opus` true, `show codec` lists OPUS. `global_codec_prefs` is not changed: desk phones' codecs stay as they are (the
`apps` profile lists its own). Then HUEPC's test calls. Undo: the copy back and the row's old value; `unload mod_opus` only with no call
on Opus.

**A6. The `apps` profile** [window; `sofia profile apps start`, no FreeSWITCH restart]:
`CT600 'cd /root/photon-changes && bash apps-profile.sh apply'`
Expected: "written: the apps profile (… settings as internal, the rest PhotonVox A1's) and the event guard's allow for 127.0.0.1/32", "the
apps profile started without a FreeSWITCH restart", every `ok` (SIP 127.0.0.1:5190, WS 127.0.0.1:5191, no WSS or TLS, Opus first, the
candidate ACL `wan.auto`, `confirm-blind-transfer`, the guard's list applied by nothing), "registrations not fewer than before". Then
`a1-check.sh` and `CT600 'fs_cli -x "show registrations count"'` (HUEPC's phones as before), the gateway's log `fs_connected`, and HUEPC's
test calls.
If the profile does not start, the script stops and says so: the fix is a FreeSWITCH restart in a window Connor names (every call on the
engine drops), never `sofia profile … restart`. Undo: `CT600 'cd /root/photon-changes && bash apps-profile.sh undo'` (stops the profile:
app registrations and calls end; internal untouched).

**A7. vox-agent 0.5.0 with the gateway's secret** [an agent restart; calls are not dropped]. `agent/install.sh` always copies the
repository's `vox_agent.py` and `vox-agent.service` and restarts, so this step also **upgrades the agent to 0.5.0** (P11's
`presence_in_domain`), from 0.4.0 if the runbook's step 9 ran, else from what is there. A copy of the three files first:
`CT600 'd=/root/vox-agent-backup-a1; mkdir -m 700 -p $d && cp -p /opt/vox-agent/vox_agent.py /etc/systemd/system/vox-agent.service /etc/vox-agent.env $d/ && ls $d'`
Then `agent/install.sh root@10.10.0.21 <key> --gateway`.
It writes `VOX_AGENT_GATEWAY_SECRET` (the same runner file the gateway got in A4) and `VOX_AGENT_GATEWAY_OPERATIONS=live`, keeping every
other line (`VOX_AGENT_BIND=10.10.0.21:8781`, the operations, `VOX_AGENT_DOMAINS`). Each phone system with app lines must be in
`VOX_AGENT_DOMAINS` (an add-domain does it for a new one): the agent refuses `live` for any other domain, so its park slots and presence
would fail. Expected: `active`; then the runbook's status read (block P6's `HttpAgent(…).status()`) gives `'agent': '0.5.0'` with the
operations and `domains_limited` as before; the gateway's presence then polls (`presence_poll_ok` once someone watches). Undo (the agent
and its unit as they were, the secret's lines gone): `CT600 'd=/root/vox-agent-backup-a1; cp -p $d/vox_agent.py /opt/vox-agent/ && cp -p
$d/vox-agent.service /etc/systemd/system/ && cp -p $d/vox-agent.env /etc/ && systemctl daemon-reload && systemctl restart vox-agent &&
systemctl is-active vox-agent'` (`--gateway-off` alone removes the secret's lines but keeps 0.5.0).

**A8. The cloud: migration 0011 (the runbook's step 3 if it has run), the web image, `set-gateway`** [tonight-safe: dormant until the
last command]:
- `VITE_GATEWAY_ORIGINS=wss://<public name>:8443` in production's `.env`, then `scripts/deploy.sh` (the web image's CSP and the softphone's
  list come from it). Expected: `smoke`-like checks pass; the softphone still shows nowhere (no instance has a gateway yet).
- The mgmtnet grant for 8782 (Connor's), then from the host: `ssh prod "$VOX exec -T api python -c 'import httpx; print(httpx.get(\"http://10.10.0.21:8782/healthz\", timeout=3).text)'"` → up.
- `cat ~/.config/photonvox/gateway-10.10.0.21.secret | ssh prod "$VOX exec -T api python -m app.manage set-gateway live-a http://10.10.0.21:8782 wss://<public name>:8443/v1/device"`
  (the secret on standard input, never a command line). Expected: the gateway's status, proved by its signature and naming live-a's
  instance id; `instance.gateway_set` audited; every phone system on live-a due (HUEPC is adopted: never pushed). Then
  `… manage gateway-status live-a`: `registry.domains` 0 until a PhotonVox-built phone system there has an app line.
Undo: `… manage set-gateway live-a off` (signs out every app device there and empties the gateway; refused while someone rings app or desk
only: `off reset-ring`).

**A9. Proof calls on a PhotonVox-built line** [Connor or the lead; never 911, 933 from an app, 988 or an N11 code]: a browser enrolled
for a user of that phone system (My phone → Turn on calls) calls the user's desk phone and back, an outside number, and another browser;
a desk phone and the browser ring together; blind and attended transfer, park and pickup; a sign-out reaches the gateway within seconds.
**TURN behind the NAT, first, before anyone but these devices enrolls** (the TURN servers are in the gateway's settings since A4, and the
relay-only proof uses them): with `--relay=tcp` and `--relay=tls` (the harness, or a browser on a network that blocks UDP) a call connects
through coturn and audio flows both ways; a relayed packet to the engine on a port outside the RTP range is dropped (the relay drop line's
counter rises: `CT600 'iptables -L INPUT -v -n | grep turn-relay'`). **If a relay-only call fails,** take the TURN servers out of the
engine's settings by hand, then let the installer check and restart the gateway when no call is up (an update keeps the engine's file and
runs `-check` over it; it refuses `--env`):
`CT600 'cp -p /etc/vox-gateway.env /etc/vox-gateway.env.bak-a1-turn && sed -i "s/^VOX_GATEWAY_TURN_URLS=.*/VOX_GATEWAY_TURN_URLS=/" /etc/vox-gateway.env'`
then `gateway/install.sh root@10.10.0.21 <key> --when-idle`. Devices then get STUN only (they reconnect after the restart), and a network
that blocks UDP fails clearly; the NAT case goes back to the lead. Undo: the `.bak-a1-turn` copy back and the same install command.
Then HUEPC's test calls, with 933 where the carrier supports it (Connor, from a desk phone, as for every engine change).

**What a restart drops on CT 600, and the kill switches:** A1-PLAN §16's two tables, and OPERATIONS.md §9-10. In short: vox-gateway,
coturn and the `apps` profile drop only app calls; FreeSWITCH drops every call (a window Connor names). Narrowest first: sign the device
out; `manage set-gateway live-a off`; `systemctl disable --now vox-gateway`; `apps-profile.sh undo`; `systemctl disable --now coturn` and
`a1-firewall.sh undo`; the web image without `VITE_GATEWAY_ORIGINS`.

## Deployed (2026-11-13, commit ba15639)

Done as one phase: b1 applied the PhotonBoard change (photonboard fea8028, 2ee8ad3) and put the overlay and the new deploy, restore, backup
and watch scripts on the host without recreating the proxy; id1 registered PhotonVox in PhotonID (project "PhotonVox", project ID
399485154214543363 = `OIDC_AUDIENCE` = `VITE_OIDC_AUDIENCE_PROJECT`; client 399485154533310467; redirect `/auth/callback`; post-logout
`/auth/signed-out` and `/`) and connected it to the directory (production directory 9c6cad9 with `vox`), appending its seven keys to the
host's `.env`; then the steps below, in order.

| Check | Result |
|---|---|
| Stack | `api`, `db`, `worker`, `web` running and healthy, `migrate` exited 0; no host ports |
| Directory | the worker's first sync answered 200 and it published the role catalog (`PUT /v1/products/vox/roles` 200) |
| Proxy | joined `vox-edge` with `docker network connect`; `caddy validate` then `caddy reload`; **not restarted** (still started 20:43:37Z) and kept its five networks; account.photonind.com answered 24 of 24 requests during the reload |
| Certificates | both obtained on the first attempt (DNS checked on Google's and Cloudflare's resolvers first) |
| Public | `vox.photonind.com` 200 with its CSP, deep links 200; `api.vox.photonind.com/healthz` 200; CORS for the app's origin; the directory's notice address refuses an unsigned request (401) |
| Other sites | PhotonID, the directory (app and API), Console (app and API), Board (portal and API): all 200 |
| Backup | run once by hand (22:13 UTC, 21 s): `vox-db.dump.enc` 111 KB in it beside the others; `vox/.env` goes into the encrypted secrets by the script's rule (not listable here without the private key) |
| Watcher | checks PhotonVox's four containers; all running and healthy; its only problem is the host's pending reboot (before this deploy) |
| Memory | api 76 MB, worker 65 MB, db 62 MB, web 4 MB; host 1710 MB available afterwards |

**Learned:**
- **Create `.env` immediately before the stack starts.** The watcher keys on `/opt/photon/vox/.env`. The file existed about 15 minutes
  before the containers did (it was waiting for id1's keys), so the 22:00 run mailed Connor "Container photonvox-… does not exist". The
  22:15 run sent the recovery.
- `scripts/deploy.sh` was committed without its execute bit; fixed.
- The first `deploy.sh` run's public checks fail until the Caddy site exists (TLS alert), as the plan said.
- An authoritative DNS query from the runner is not reliable (its UDP 53 is intercepted: even known names answer SERVFAIL). Check names
  with DNS over HTTPS instead.

**Later deploys:**
- 2026-11-13 about 22:50 UTC, cd4ed49: sign-in on the suite's shared module (ph-auth). The API answered 503 through the proxy for about
  20 seconds while it was recreated (Caddy's 15-second health check), then 200; Board, the directory and Console answered throughout.
  Checked signed out in production (`web/scripts/signin-prod-check.mjs`): at 1440×900 and 390×844 a deep link goes straight to PhotonID's
  sign-in form with redirect `/auth/callback`, one trip, no page of PhotonVox's own, no iframe. id1 drops the old `/` post-logout address.

- 2026-11-13 about 22:36 UTC, 3a282eb: Photon staff from the directory, migration 0006. Backup first:
  `/opt/photon/backups-manual/pre-vox-staff-20261113T223517Z/vox-db.dump` (mode 600, read back: 37 tables of data; outside `backups/`, so it
  takes no rotation slot). `migrate` ran 0005 → 0006; api and worker healthy; Board, the directory and Console 200. Then id1 switched
  PhotonVox on for the organization PhotonConsole uses: the worker's next pull (22:37) brought in Connor with `is_staff` and
  `is_platform_admin` true (from the directory: platform administrator, partner Photon) and owner of that organization, one
  `directory.staff_flags` audit event, cursor 22, no error. Signed out, a deep link still goes straight to PhotonID at 1440 and 390.

- 2026-11-14 about 04:35 UTC, 6ff13a7 (protections for HUEPC, part P, Connor's go): backup first
  `/opt/photon/backups-manual/pre-vox-protections-20261114T043315Z/` (vox-db.dump 128 KB, read back: 37 tables of data; vox.env), mode 600.
  `.env` gained `OIDC_WEB_CLIENT_ID` (copied on the host from `VITE_OIDC_CLIENT_ID`) and `VITE_DIRECTORY_AUDIENCE_PROJECT`. `migrate` ran
  0007 → 0009; api, worker and web healthy (about 20 s of 503 while the API's container became healthy, as before); Board, the directory,
  Console and PhotonID 200. Staff count unchanged (1); HUEPC ready, version 1, adopted, drift 0; `/v1/summary` and the door-stations feed
  401 without a token; signed out, a deep link goes straight to PhotonID at 1440 and 390. id1 told the summary is live.
  (`signin-prod-check.mjs` takes a screenshot folder and runs from `web/`.)

- 2026-11-14 about 14:41 UTC, 643f983 (photon-ui's sign-in, 2bceada, re-vendored for id1; Connor's "Please deploy", the operator's go):
  web only, no migration (0009), nothing on CT 600. api, worker and web healthy; Board, the directory and Console 200; HUEPC ready,
  version 3. Signed out, a deep link goes straight to PhotonID at 1440 and 390. **As the QA account, a session begun without the
  directory's audience** (its token refused by the directory, 401, and its stored scope without it, as the older app left them): on
  reload it was dropped once, signed in again at once with the PhotonID session, and the switcher's request
  (`/v1/me/apps?organization=guardtest`, from vox.photonind.com) answered 200 with the account's six products; reloading again made no
  further trip (no loop). The QA account has no PhotonVox role, so it sees "No access to PhotonVox" and not the switcher itself.

- 2026-12-10 about 15:37 UTC, 4937fb6 (the demo rollout, Connor's go; DEMO.md P1, P3-P5): no migration (production is at **0010**, read
  in the database: the 2026-11-27 deploy did run it, so "no migration" there was wrong). Backup `/opt/photon/backups-manual/pre-vox-demo-20261210T153545Z/`
  (38 tables of data). About 25 s of 503. api, worker, web healthy, no errors; HUEPC ready, version 3. Then the demo (photon-suite DEMO.md):
  mgmtnet gateway `vox-staging` (CT 610, 10.2.2.3, brings 10.10.0.60/32; grant console -> tcp/5432, 8780; hub applied and confirmed; mgmtnet 80a6619),
  CT 610's `wg-mgmt` (key made there), its iptables line and `pg_hba` line for 10.2.1.5 (backups `*.bak-20261210-*`), and on this host
  `/etc/wireguard/wg-mgmt.conf` AllowedIPs += 10.10.0.60/32 (backup `.bak-20261210`; set live with `wg set` and a route). `manage add-instance demo-sim
  vox-staging sipp-upstream=895b6ff4-... simulated` (instance c0b5a2bd), `set-agent demo-sim http://10.10.0.60:8780` (22 registrations seen), the dev
  stack's demo removed first, then `manage demo seed demo-sim`: version 1 ready, 12 of 12 checks; no emergency number or carrier request for the demo.
  The simulator restarted with the new logins (22 phones registered) and `reset` (5,488 calls back-filled). The production dashboard reads the demo.
  **P2 done the same day (about 17:20 UTC), each command approved by Connor:** on CT 600 the agent `eb232f10` -> `eccbea08` (backup
  `vox_agent.py.bak-20261210`), `/etc/vox-agent.env` (backup `.bak-20261210`): operations `status,cache/delete,check,live`,
  `VOX_AGENT_DOMAINS=huepc.pbx-pa.photoninfra.xyz` (audit VOX-B-3, -7 closed); restarted (the call in progress unaffected); `grant select
  (voicemail_message_uuid, domain_uuid, voicemail_uuid, created_epoch, message_status) on v_voicemail_messages to photonvox_ro` (`photonvox_rw`
  inherits it; undo: the matching `revoke`). Checked from production: Hickory's dashboard has every part (7 of 10 phones online, trunk ok,
  voicemail counted). Rollback: the two backups and `systemctl restart vox-agent`.
- 2026-11-27 about 20:21 UTC, 51b9510 (audit 2026-11-17 fixes, incl. VOX-A-1, and photon-ui 031c370; Connor's go): no migration, nothing
  on CT 600. Checked first: `.env` has `OIDC_WEB_CLIENT_ID`; HUEPC ready, version 3, protections on, nothing queued or publishing; no
  hours span past 24:00 in the draft or any published version. Backup `/opt/photon/backups-manual/pre-vox-audit-20261127T202014Z/vox-db.dump`
  (mode 600, read back: 38 tables of data). About 20 s of 503 while the API became healthy; api, worker, web healthy, no error in the logs;
  Board, the directory and Console 200. vox-agent on CT 600 is NOT reinstalled yet (VOX-B-3, -7: still open). (Noted afterwards
  from the repository, production not read: 51b9510 contains migration 0010 and the dashboard as the home page, both committed after
  643f983, and the compose `migrate` service runs before the API starts, so "no migration" is probably wrong: to confirm with
  `alembic current` at the next deploy.)

**Open:**
- **Connor's first real sign-in:** PhotonVox now has his account and flags (PhotonVox switched on for PhotonConsole's organization,
  2026-11-13), but nobody has signed in yet.
- `PLATFORM_ADMIN_SUBS` is a fallback for one release: remove it in the next one.
- GATE 1c and Step 1's adoption of the live domains.

## Where it runs

| What | Where |
|---|---|
| Host | The Vultr host `photon-infra-a` (`ssh prod`, user `deploy`), beside PhotonID, the directory, PhotonConsole and PhotonBoard |
| Folder | `/opt/photon/vox` (owned by `deploy`); its `.env` exists only there (mode 600) and in the nightly encrypted backup |
| Stack | Compose project `photonvox`: `db` (its own Postgres, volume `photonvox_db_data`), `migrate` (one-shot), `api`, `worker`, `web`. Files: `docker-compose.yml` + `docker-compose.prod.yml` |
| Names | `vox.photonind.com` (the web app) and `api.vox.photonind.com` (the API), DNS only (grey cloud), pointing at the host (144.202.2.169) |
| Proxy | The shared Caddy (`photonboard-proxy-1`), site file `deploy/caddy/vox.caddy`, network `vox-edge`, containers addressed as `vox-web` and `vox-api` (never `web`/`api`: another product's `api` shares the proxy's other networks) |
| Engines | In the colo, reached over mgmtnet: the host is overlay peer `console-host`, 10.2.1.5; Docker masquerades the containers to it |

## Memory

The host has 3916 MB, about 1950 MB available (2026-11-13), 520 MB of swap in use. Measured in the rehearsal (idle, after start):

| Container | Ceiling | Idle use |
|---|---|---|
| api | 256 MB | 76 MB |
| worker | 160 MB | 66 MB |
| db | 256 MB (+128 MB swap), `shared_buffers` 64 MB, 40 connections | 42 MB |
| web | 32 MB | 5 MB |
| migrate | 192 MB, runs once per deploy and exits | |
| **Total** | **704 MB** (+192 during a deploy) | **about 190 MB** |

A deploy builds the two images on the host (pip and `npm ci` + Vite: a few hundred MB for a minute or two), as PhotonConsole's deploy does.
The watcher already alerts below 300 MB available. **The move to its own VPS** (decision 18) comes with paying customers, or when the host's
available memory stays under about 800 MB.

Seen while measuring (for the suite's OPERATIONS, not changed here): PhotonConsole's five containers have no memory ceilings, and the host
watcher's container list covers PhotonBoard and PhotonID only (not PhotonConsole or the directory).

## Rehearsed

`scripts/rehearse-deploy.sh` runs the whole deploy on LXC 800 with nothing of production and removes it afterwards (20 checks, passing
2026-11-13): the stack with the prod overlay, healthy, migrations run, no host ports; a stand-in for the shared proxy (the same `secure`
snippet and `import sites/*.caddy`, already serving another site) joined to `vox-edge` with `docker network connect`, `caddy validate`,
`caddy reload`; the other site answered throughout, the proxy was not restarted and kept its other network; `vox.photonind.com` serves the app
with its Content-Security-Policy, deep links work, the API's health, CORS for the app's origin, a 3 MB body refused by the proxy; the backup's
dump line (110 KB on an empty database, over the script's 4 KB sanity check).
GATE 1c's script was rehearsed on staging (13 checks, a second apply refused, undo, staging's `pg_hba` restored byte for byte).

## What needs Connor before the first deploy

1. **DNS:** `vox.photonind.com` and `api.vox.photonind.com`, A records to 144.202.2.169 (and AAAA if the other names have one), grey cloud.
2. **PhotonID:** an application for PhotonVox (PKCE, no secret): redirect `https://vox.photonind.com/auth/callback`, post-logout
   `https://vox.photonind.com/`. Its client ID and project ID go in `.env` (`VITE_OIDC_CLIENT_ID`, `VITE_OIDC_AUDIENCE_PROJECT`,
   `OIDC_AUDIENCE`). Connor's PhotonID subject in `PLATFORM_ADMIN_SUBS`.
3. **The directory (GATE 1b):** `vox` in its catalog and PhotonVox connected (`python -m app.manage connect-product vox` in the directory's
   API container, on the same host). In production the API refuses to start without `DIRECTORY_CLIENT_ID`, `DIRECTORY_CLIENT_SECRET` and
   `DIRECTORY_NOTICE_SECRET`. The secrets can go straight from that command into PhotonVox's `.env` on the host without being shown.
4. **The PhotonBoard change** (`deploy/proposals-photonboard.patch`, applies cleanly to photonboard `8f30b18`; a PhotonBoard repo change):
   - `docker-compose.vox-edge.yml`: keeps the proxy on `vox-edge` whenever it is recreated. **Without it, the next PhotonBoard deploy
     recreates the proxy without `vox-edge` and PhotonVox answers 502** (the directory's incident earlier today).
   - `deploy-photon-host.sh` and `restore-host.sh`: include that overlay when `vox.caddy` exists (as for the directory); the deploy also
     checks `vox.photonind.com`.
   - `backup-host.sh`: `vox-db.dump.enc` (encrypted like the others, with the same size check) and `vox/.env` in the encrypted secrets.
   - `photon-watch.sh`: PhotonVox's four containers, when it runs on the host.
   - `deploy/caddy/sites/vox.caddy.example`.
5. **Go-ahead for the host steps below** (production).

Not needed for the first deploy: GATE 1c (only when Step 1's adoption is built), the Postmark token for voicemail email, the Google key for
text-to-speech, the mgmtnet change (none: see "Reaching the engines").

## The first deploy (exact commands, from the runner, in this order)

```bash
# 1. The PhotonBoard change on the host, WITHOUT a PhotonBoard deploy (its deploy recreates the proxy). After it is committed in photonboard:
scp ~/projects/photonboard/docker-compose.vox-edge.yml prod:/opt/photon/photonboard/
scp ~/projects/photonboard/scripts/{backup-host,deploy-photon-host,restore-host,photon-watch}.sh prod:/opt/photon/photonboard/scripts/

# 2. The network and the folder.
ssh prod 'docker network create --label photon.product=vox vox-edge && mkdir -m 750 /opt/photon/vox'

# 3. The .env, generated on the host (the passwords and key are never shown or copied anywhere else).
ssh prod 'cd /opt/photon/vox && umask 077 && { for k in POSTGRES_PASSWORD APP_DB_PASSWORD SYSTEM_DB_PASSWORD; do echo "$k=$(openssl rand -hex 24)"; done
  echo "SECRETS_KEY=$(openssl rand 32 | base64 | tr "+/" "-_")"; } > .env'
#    Then the public values (from .env.example: OIDC_*, CORS_ORIGINS, DIRECTORY_URL, VITE_*, PLATFORM_ADMIN_SUBS) appended with `cat >> .env`,
#    and the directory's three values from connect-product (GATE 1b), piped in on the host.

# 4. Build and start (rsync of the current commit, `up -d --build`, checks). Its public checks fail until step 5: that is expected the first time.
scripts/deploy.sh

# 5. The proxy: join vox-edge, add the site, check it, reload gracefully. NEVER recreate the proxy for this.
ssh prod 'docker network connect vox-edge photonboard-proxy-1'
scp deploy/caddy/vox.caddy prod:/opt/photon/photonboard/deploy/caddy/sites/vox.caddy
ssh prod 'docker exec photonboard-proxy-1 caddy validate --config /etc/caddy/Caddyfile && docker exec photonboard-proxy-1 caddy reload --config /etc/caddy/Caddyfile'

# 6. Checks: PhotonVox, every other product on the proxy, memory.
curl -s -o /dev/null -w "vox %{http_code}\n" https://vox.photonind.com/; curl -fsS https://api.vox.photonind.com/healthz; echo
for u in https://board.photonind.com/ https://account.photonind.com/ https://console.photonind.com/ https://id.photonind.com/.well-known/openid-configuration; do curl -s -o /dev/null -w "$u %{http_code}\n" "$u"; done
ssh prod 'docker stats --no-stream --format "{{.Name}} {{.MemUsage}}" | grep photonvox; free -m | sed -n 2p'

# 7. One backup by hand, to see PhotonVox in it (the nightly one runs at 03:30).
ssh prod '/opt/photon/photonboard/scripts/backup-host.sh && ls -l "$(ls -1d /opt/photon/backups/2*/ | sort | tail -1)" | grep vox'
```

`caddy validate` failing stops step 5 before the reload: nothing changes for the other sites. Caddy gets the two certificates by itself
once DNS points at the host (step 1 of the go-ahead list before any of this).

**Later deploys:** `scripts/deploy.sh` alone (a clean tree; the host gets exactly the commit; `.env` never overwritten or deleted;
migrations run in the one-shot `migrate` service before the API and worker start; the proxy is not touched). Since 2026-12-22 (December audit,
OPS-5) it first makes a sealed dump of the database (`/opt/photon/backups/vox-deploy/`, the newest five) and keeps the images that run as
`photonvox-api:previous` and `photonvox-web:previous`; it stops at the first failure and says `deployed <sha>` only when every container runs
that commit and the site answers. Its last line is the thing to look at: anything but `deployed <sha>` is not deployed. **The first deploy with
this script** finds images without a commit label: the dump is then named `…-unknown`, and that is fine.

**Rollback:** the images that ran before, which `deploy.sh` prints when a check fails:
`ssh prod "cd /opt/photon/vox && IMAGE_TAG=previous docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --no-build --no-deps api worker monitor web"`.
It leaves out `migrate`, which would fail on migrations the old commit does not know; the old code runs on them as long as they only added
things. *(Tested against fakes, not on a real host.)* The previous commit with `scripts/deploy.sh` works only when no migration came in between.
When a migration changed data, the database has to go back too: the dump in `/opt/photon/backups/vox-deploy/`, restored as below (it needs the
backup key, which is Connor's). To take PhotonVox off the host entirely: remove `vox.caddy`, validate and reload
Caddy, `docker network disconnect vox-edge photonboard-proxy-1`, `docker compose -f docker-compose.yml -f docker-compose.prod.yml down` (the
volume stays until it is removed on purpose).

**Restore:** the nightly `vox-db.dump.enc` (decrypted with the backup key, which is on neither machine) into a fresh `db`:
`pg_restore -U photonvox -d photonvox --no-owner --clean --if-exists`, then the `.env` from the encrypted secrets.
(pg_dump warns about circular foreign keys in TimescaleDB's own catalog, as for PhotonConsole's dump; harmless.)

## Android sign-in with PhotonID

Register the app in PhotonID first (the steps are in [A3-SIGNIN.md](A3-SIGNIN.md) section 5), then set `OIDC_APP_CLIENT_IDS=<its client id>` in the
host's `.env` and recreate `api` only (`docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d api`). No web rebuild, no
migration. Empty (the default): the app signs in with a pairing code only. Roll back by emptying the line and recreating `api`.

## Telnyx (second carrier): see docs/TELNYX.md

Migration 0024, `manage carrier-set telnyx`, `set-own-gateway`, `carrier-number-adopt` and `set-routing` put a phone system on Telnyx; nothing there is run by a deploy.

## Reaching the engines

- **mgmtnet: no change.** The existing grant `console → gateway:fusionpbx` on tcp/5432 and tcp/8780 is from the host's overlay address
  10.2.1.5, and PhotonVox's containers leave the host as that address. The live engine's iptables already accept 10.2.1.5 on 5432
  (PhotonConsole's `photon_ro`). Proposal for the mgmtnet repo: the `console` group's description ("reads the FusionPBX ... and nothing else")
  should name PhotonVox too, or PhotonVox gets its own group when it moves to its own VPS (a new peer and address, then a grant of its own).
- **Port 8780 on the live engine is PhotonConsole's status shim.** vox-agent (Step 2) needs another port there (8781): a grant change and
  an iptables rule for 10.2.1.5, in Step 2.
- **GATE 1c**, below: the read-only role and its `pg_hba` line.
- The live engine is registered in PhotonVox as **monitored only**. Apply (which writes upstreams and mail settings) must never run against
  it; Step 1 builds that refusal, and the role's read-only defaults and grants would refuse the writes anyway.

## GATE 1c: PhotonVox's read-only role on the live engine (for Connor's approval)

`engine/live/gate-1c.sql` (the grants) and `engine/live/gate-1c.sh` (`check`, `apply`, `verify`, `undo`). The role `photonvox_ro` logs in
from 10.2.1.5 only, is read-only by default (`default_transaction_read_only`, a 15-second statement timeout, 4 connections), and reads
column by column: domains; extensions without their SIP password; voicemail boxes without their PIN; numbers; menus without their PIN;
ring groups; upstreams by name only (no logins); call history without the raw XML/JSON, recordings or callers' network addresses. Nothing of
FusionPBX's users; no dial plans until R2. No iptables or mgmtnet change. No restart: `pg_reload_conf()`.

Each command needs approval; 3 and 5 are read-only.

```bash
# 1. Copy the two files to the Proxmox host's /tmp.
scp engine/live/gate-1c.sh engine/live/gate-1c.sql py:/tmp/
# 2. Into CT 600's /root/photon-changes (where the block route's SQL is kept), then remove the copies on py.
ssh py 'pct exec 600 -- mkdir -p /root/photon-changes && pct push 600 /tmp/gate-1c.sh /root/photon-changes/gate-1c.sh && pct push 600 /tmp/gate-1c.sql /root/photon-changes/gate-1c.sql && rm /tmp/gate-1c.sh /tmp/gate-1c.sql'
# 3. Read-only: photon_ro's line for 10.2.1.5 (the new line goes under it), the firewall rule, listen_addresses, no photonvox_ro yet, the 10 tables.
ssh py 'pct exec 600 -- bash /root/photon-changes/gate-1c.sh check'
# 4. The change: pg_hba line (a copy kept as pg_hba.conf.before-gate-1c), the role with a generated password (photonvox_ro.pass, mode 600), reload, verify.
ssh py 'pct exec 600 -- bash /root/photon-changes/gate-1c.sh apply'
# 5. Read-only, any time later: the same checks.
ssh py 'pct exec 600 -- bash /root/photon-changes/gate-1c.sh verify'
# Undo: removes the role and the line, reloads.
ssh py 'pct exec 600 -- bash /root/photon-changes/gate-1c.sh undo'
```

`apply` refuses to start if photon_ro's line is not there or `photonvox_ro` already exists, and stops on the first error (then `undo`).
The password is used once: entered in PhotonVox (Platform → Instances, sealed with `SECRETS_KEY`), then the file is deleted. The first real
login from the host is PhotonVox's own health check for the instance.
