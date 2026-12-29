# SIP text messages off, XML DTDs off (the live engine, and every new one)

**Done on the live engine on 2026-12-22** (section (g)), after a rehearsal on staging the same day (section (d)). Section (a) is the procedure as it
was run, kept for the next engine or for doing it again; (c) is the way back. The files it uses are in `engine/live/chat-off/`.

**This is a stopgap until FreeSWITCH 1.11.5.** It closes two of 1.11.1's published flaws and none of the others: see "What 1.11.1 leaves open" below.
The upgrade is in `docs/ENGINE-UPGRADE.md`.

| Setting | What FreeSWITCH reads | Works without a restart? | Closes |
|---|---|---|---|
| `enable-chat=false` | a parameter on each SIP profile (FusionPBX table `v_sip_profile_settings`) | Yes: `sofia profile <name> rescan`, one per profile. The database rows alone, or `reloadxml` alone, change nothing | GHSA-mg63-h38w-8p9p (a text message runs commands) |
| `xml_disable_dtd=true` | a global variable of the core (`global_setvar`, and a `set` line in `/etc/freeswitch/vars.xml`). Not a `switch.conf` parameter and not a profile setting | Yes: `global_setvar`, at once. The variable is read each time a DTD is parsed | GHSA-f73w-xph4-pjp3 (one request crashes the engine) |

- No step here restarts FreeSWITCH.
- **With chat off, a sender still gets `202 Accepted`.** The text is dropped silently. So a 202 does not mean chat is on.
- "DTD off" means the declarations are ignored; the XML itself is still accepted. The engine does not refuse the document.

## New engines, restored engines, new SIP profiles

FreeSWITCH has both the other way by default, so an engine has them only when somebody puts them there:

- `engine/staging/build.sh` (a new engine) and `engine/scratch/install.sh` (the scratch image) end with both, and stop with an error when FreeSWITCH
  does not have them. `engine/live/restore_engine.sh` adds them when the backup is from before 2026-12-22. The three hold the same block; the
  engine tests compare it with the kit's SQL.
- The `apps` profile is rendered with `enable-chat=false`, whatever `internal` holds (`overrides()` in `engine/apps_profile.py`).
- **A SIP profile added later has chat ON** until its row is written. A new profile is step 4 for its row, then its start.
- Who notices when one is missing: `scripts/staging-check.sh` (staging), `engine/live/a1-check.sh` (read only, on the live engine) and
  `apps-profile.sh verify` look at every enabled SIP profile, at the row for `xml_disable_dtd` and at the running engine.
  *An engine built before 2026-12-22 fails these checks until this procedure is done on it. That is the intent.*

## What 1.11.1 leaves open

Both settings on, these stay open until the upgrade (advisories as read on 2026-12-22):

| Advisory | Fixed in | What it allows | What stands in front of it here |
|---|---|---|---|
| GHSA-xjxm-9qx6-w3fj | 1.11.2 | a registered phone runs commands on the engine through a crafted call transfer | the phone needs a SIP password; an app's transfer goes through vox-gateway, which takes digits, `*`, `#` and `+` only. Nothing for a desk phone's password in the wrong hands |
| GHSA-fvjx-g9x8-3xqh | 1.11.2 | a crafted call offer crashes the engine | for apps, vox-gateway's check of every audio description (VOX-B-7, once that gateway is installed). For SIP on 5060: only the router's address list |
| GHSA-6368-jw63-r8g2, GHSA-xrp9-7wv5-xr8c | 1.11.2 | a registered phone crashes the engine with a very long number or name (needs `manage-presence`, which the busy lamps use) | the phone needs a SIP password |
| GHSA-f3xg-63wg-hjw4 | 1.11.2 | a crash through control packets during a video call | nobody here uses video; the gateway lets no app offer it (VOX-B-7) |
| GHSA-mjp3-3cq2-hxj4 | 1.11.2 | a crash or worse through a T.38 fax call | no fax destination on the engine (keep it so: docs/ENGINE-UPGRADE.md) |
| GHSA-w9xc-63w2-7q4x | 1.11.2 | flooding a call's audio port makes it one-way | the audio ports are open to the router's address list only |
| GHSA-rc25-33hp-6mv2, GHSA-8ghv-ccjr-4cx9 | 1.11.2 **plus a setting each** | softphone audio redirected or impersonated | nothing |
| GHSA-cw2f-3w8g-4x9q | not by the upgrade | a desk phone's audio redirected while the call is set up | nothing. Its settings cut the first 3 seconds of a phone behind a router, so they stay off (docs/ENGINE-UPGRADE.md, 1c) |

The live router lets only HTC, voip.ms and Telnyx reach the SIP ports (our records). **If those ports are ever opened wider, do the upgrade first.**

## (a) The live procedure

Rules while doing it:
- Never `sofia profile <name> restart`, never restart the FreeSWITCH service.
- One step at a time. If the output is not what is written here, stop and use the way back in (c).
- Steps 1 and 3 change nothing. Steps 0 and 2 only write files under `/root/photon-changes` (step 2 also makes FusionPBX write its cached `sofia.conf` again). Steps 4 to 9 change the engine: Connor approves each command that goes through `ssh py`.
- The steps themselves were run on staging. The `ssh py` / `pct` wrapping was not, because it reaches the live host. Feeding a step to `bash -s` was tested on staging over ssh.

Set up in the shell you work from:

```bash
KIT=<a checkout of this repository>/engine/live/chat-off
L() { ssh py 'pct exec 600 -- bash -s'; }     # runs what it is given on standard input, as root in CT 600
```

### Step 0. Copy the kit (files only)

The kit is the 12 files of `engine/live/chat-off/` in this repo.

```bash
ssh py 'mkdir -m 700 /tmp/chat-off-kit' && scp -q "$KIT"/* py:/tmp/chat-off-kit/
ssh py 'pct exec 600 -- install -d -m 700 /root/photon-changes/chat-off-kit && for f in /tmp/chat-off-kit/*; do pct push 600 "$f" "/root/photon-changes/chat-off-kit/$(basename "$f")"; done; rm -r /tmp/chat-off-kit'
L <<'X'
cd /root/photon-changes/chat-off-kit && sha256sum *
X
```

Expected, exactly:

```
cab35c4df5d8bd432507c6ea0e45ee715dcf505646dd01ac54b3d47b86d8fc19  backup.sh
df7ea016563955549fbe6bc7f1c275acf33b28c886246ace3c8b2d48b2c265e3  chat_del.sql
375a6bc87208d34f274037f5a7eb1da5967fc592a7753d546e595f2b7b4ea193  chat_off.sql
086f2fb9be895f9573d72c59a1af0623146951f6995197a8609d06c0e0ce4e0c  chat_true.sql
33e0fcd749844b19a68ef51e005678c5f678cee98ea9a5d812117d7ac904aa9a  dtd_del.sql
b0948a00e9c6c8e7875a63b143e51293059581828f7b221fa8cb932e42772fc6  dtd_row.sql
cfb46abd8ffd2623ef26f64fc9310bf4484e90e88f4c0706343c629639e222ff  dtdcheck.sh
7a80f7c79349e10acb2ebfb45e1b085940034d371ec2d234afdc3316924bca2c  read.sh
2ab469b5ebea90a2be80cc9b5a005fbb6d122efdb40588206669c7cd8287fc8f  render.sh
dadd9d81318f07bf575cae0dc13c0c20bc3204641ec8aa214dd19d1b3fa6dcca  rescan.sh
a9519a46c26c63b5c2b9158bec885251f23c38b56a3675667c6cc020ec3f56e9  textprobe.py
56348d38b646cc97d452fe3353c1e5a2801c1fea33a42e6f92a79e6eb91cbdc0  varcheck.sh
```

### Step 1. Look first (read-only)

```bash
L <<'X'
K=/root/photon-changes/chat-off-kit
bash $K/read.sh; echo ----; bash $K/varcheck.sh
X
```

Write down the profile names, the gateways that are `REGED`, and the registration count.

| Line | Expected | Stop if |
|---|---|---|
| `host` | CT 600's name and 10.10.0.21 | any other address |
| `version` | `1.11.1-release` | another version: read its source first |
| `library knows xml_disable_dtd` | `1` | `0`: the engine would ignore the name silently |
| `calls` | `0 total.` for a quiet moment | see step 6 |
| profiles | all `RUNNING`. By our records `internal`, `external`, `htc`, their IPv6 twins, and `apps` if it was installed | a running profile has no row in the database (step 4 would miss it) |
| chat, message and presence settings | only `manage-presence`, and perhaps a disabled `send-message-query-on-register` | an `enable-chat` row already exists, or `proxy-message` is there (FreeSWITCH handles that one before it looks at `enable-chat`) |
| Security variables | `disable_system_api_commands=true`, `disable_system_app_commands=true` | `xml_disable_dtd` is already there |
| `varcheck.sh` | no `DIFFERS` line, and `not 'set': 0` | a `DIFFERS` line, or a count above 0: a rescan reads `vars.xml` again and would load those values too. Find out why first |

### Step 2. Backup

```bash
L <<'X'
bash /root/photon-changes/chat-off-kit/backup.sh
X
```

Expected: `params: before N, now N` (the same number twice), nothing under `enable-chat lines added:`, **`other differences: 0`**, `tables in the dump: 4`, a list of files, and `B=/root/photon-changes/chat-off-<time>`.
If `other differences` is not 0, somebody changed SIP settings in the database that were never loaded, and a rescan would load them as well. Stop and find out what they are. The render files hold the trunk passwords: don't print them (they are mode 600 in a mode 700 folder; step 10 removes them).

### Step 3. The state before, by behavior (changes nothing)

```bash
L <<'X'
python3 /root/photon-changes/chat-off-kit/textprobe.py
X
```

The engine sends itself one harmless text per profile, to an extension that doesn't exist. Expected: `-> chat is ON` for each profile (`answer 407`, or `processed by the engine: yes`). `not tested` can appear for an IPv6 profile. This run matters: it shows that the check can see "on" here. fail2ban's filters match only REGISTER and INVITE, so the probe can't get the engine's own address banned.

### Step 4. Put the setting in the database (the running engine doesn't change yet)

```bash
L <<'X'
cd /; runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 < /root/photon-changes/chat-off-kit/chat_off.sql
X
```

Expected: one line for every profile, each ending in `|enable-chat|false|t`, for example `internal|enable-chat|false|t`. Any line that ends differently: stop, and use (c) 1.

### Step 5. Have FusionPBX write the configuration again, and compare

```bash
L <<'X'
B=$(ls -1d /root/photon-changes/chat-off-2* | tail -1); bash /root/photon-changes/chat-off-kit/render.sh "$B" chat
X
```

Expected, with P as the number of enabled profiles (5 on staging): `params: before N, now N+P`, then ` P <param name="enable-chat" value="false"></param>`, then **`other differences: 0`**. Anything else: stop.

### Step 6. Make each profile read it (one command per profile)

Start with `apps` (if it is there), then `internal`, then the trunk profiles, then the IPv6 twins. Use the names from step 1.

```bash
L <<'X'
bash /root/photon-changes/chat-off-kit/rescan.sh apps
X
```

Then the same with `internal`, `htc`, `external`, `internal-ipv6`, `htc-ipv6`, `external-ipv6`.

Expected each time:

```
channels up: 0
Reload XML [Success]
+OK scan complete
channels up: 0
Ext-RTP-IP <the public address, as before>
Ext-SIP-IP <as before>
registrations <as before>
SAME: profiles, gateways, addresses and registrations are as before
```

- The script refuses while calls are up. On staging a call kept its sound both ways through all five rescans, so `rescan.sh <name> --calls-ok` is possible, but wait for no calls on `htc` and `external` if you can: staging's trunks were not registered, so that part is known from the source only.
- `CHANGED` with only the registration count off by one or two is a phone coming or going. `CHANGED` with a gateway or an `Ext-` address: stop, and go to (c).
- The engine's log gets one `Ignoring duplicate gateway` warning per gateway. That is normal: it keeps the running gateway as it is.

### Step 7. Confirm chat is off

```bash
L <<'X'
python3 /root/photon-changes/chat-off-kit/textprobe.py
X
```

Expected: `answer 202  processed by the engine: no  -> chat is OFF` for every profile that said `ON` in step 3.

### Step 8. DTDs off in the running engine (works at once)

```bash
L <<'X'
fs_cli -x 'global_setvar xml_disable_dtd=true'; fs_cli -x 'global_getvar xml_disable_dtd'; echo
X
```

Expected: `+OK`, then `true`.

### Step 9. Keep it after a restart: the FusionPBX row and the file

Both are needed. The engine reads only the file, and FusionPBX writes the whole file again from its rows whenever somebody saves a variable in the web page.

```bash
L <<'X'
B=$(ls -1d /root/photon-changes/chat-off-2* | tail -1)
(cd /; runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 < /root/photon-changes/chat-off-kit/dtd_row.sql)
grep -c 'data="disable_system_app_commands=' /etc/freeswitch/vars.xml
sed -i '/data="disable_system_app_commands=/a <X-PRE-PROCESS cmd="set" data="xml_disable_dtd=true" />' /etc/freeswitch/vars.xml
diff "$B/vars.xml" /etc/freeswitch/vars.xml; ls -l "$B/vars.xml" /etc/freeswitch/vars.xml
X
```

Expected: three `Security|...|true|set|t` lines with `xml_disable_dtd` among them, then `1`, then exactly one added line (`> <X-PRE-PROCESS cmd="set" data="xml_disable_dtd=true" />`), and the same owner and mode on both files.
If the count is `0`, nothing was added. Then add the line at the end of the file (`echo '<X-PRE-PROCESS cmd="set" data="xml_disable_dtd=true" />' >> /etc/freeswitch/vars.xml`; the file has no closing tag, so the end is fine) and run the diff again. This variant was not run on staging.

Then load it:

```bash
L <<'X'
fs_cli -x reloadxml; fs_cli -x 'global_getvar xml_disable_dtd'; echo
X
```

Expected: `+OK [Success]`, then `true`.

### Step 10. Look again, and tidy up

```bash
L <<'X'
K=/root/photon-changes/chat-off-kit; B=$(ls -1d /root/photon-changes/chat-off-2* | tail -1)
bash $K/read.sh > $B/state-after.txt; diff $B/state-before.txt $B/state-after.txt
shred -u $B/render-*.xml $B/sofia.conf.cache 2>/dev/null; ls $B
X
```

Expected: the diff shows only the new `enable-chat=false` lines, the `xml_disable_dtd` lines, and perhaps the counts of calls and registrations (also the number after `RUNNING`). Left in the folder: `state-after.txt state-before.txt tables.dump vars.xml`.
Then have a person make one ordinary call in, one ordinary call out, and one between two desk phones, and look at one lamp. **Never call 911, 9911, 933, 988, 112 or any N11 code as a test.**

## (b) How to confirm it took effect

1. **Chat:** step 7 against step 3, `ON` before and `OFF` after. The proof is that the 407 (or the "processed" line) is gone. `sofia status profile <name>` does not show this setting.
2. **DTD, value:** `fs_cli -x 'global_getvar xml_disable_dtd'` says `true` (before: `-ERR no reply`), also after `reloadxml`.
3. **DTD, behavior (optional):** `bash /root/photon-changes/chat-off-kit/dtdcheck.sh`. It writes a throwaway answer for `translate.conf` with one small harmless entity into FusionPBX's cache folder, has the engine look it up, and removes it. Off: `description="entity: &amp;voxtest;"`. Still on: `description="entity: expanded"`. It refuses if `mod_translate` is loaded or the file exists. Steps 8 and 9 are enough without it.

## (c) The way back

Neither part needs a restart. Do only the part that causes trouble.

**1. Chat back on.** Deleting the rows is not enough: a running profile keeps the last value it was given. So write `true` first, rescan, then remove the rows.

```bash
L <<'X'
K=/root/photon-changes/chat-off-kit
cd /; runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 < $K/chat_true.sql
rm -f "/var/cache/fusionpbx/$(fs_cli -x hostname).configuration.sofia.conf"
X
```

Expected: `<profile>|true` for each. Then step 6 for each profile, and step 3's probe says `ON`. After that, tidy up:

```bash
L <<'X'
K=/root/photon-changes/chat-off-kit
cd /; runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 < $K/chat_del.sql
rm -f "/var/cache/fusionpbx/$(fs_cli -x hostname).configuration.sofia.conf"
X
```

Expected: `enable-chat rows left|0`. The profiles stay on. If you stopped before step 6, only this last block is needed.

**2. DTDs back on.**

```bash
L <<'X'
B=$(ls -1d /root/photon-changes/chat-off-2* | tail -1)
(cd /; runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 < /root/photon-changes/chat-off-kit/dtd_del.sql)
sed -i '/data="xml_disable_dtd=/d' /etc/freeswitch/vars.xml; cmp "$B/vars.xml" /etc/freeswitch/vars.xml && echo "vars.xml = backup"
fs_cli -x reloadxml; fs_cli -x 'global_setvar xml_disable_dtd='; fs_cli -x 'global_getvar xml_disable_dtd'; echo
X
```

Expected: `xml_disable_dtd rows left|0`, `vars.xml = backup`, `+OK [Success]`, `+OK`, `-ERR no reply`. The `global_setvar` line is the one that turns it back on; `reloadxml` alone leaves the variable `true`.

**3. Last resort:** `tables.dump` in the backup folder holds the four FusionPBX tables as they were (`pg_restore -l` lists them). It was not restored in the rehearsal.

## (d) What was tested on staging, with results

Staging: FreeSWITCH 1.11.1 (git c2c5964, 2026-05-26), FusionPBX 5.5.12, 5 profiles, 28 registrations, 3 gateways (none registered).

**Source.** Five files from staging's source tree (`switch_xml.c`, `mod_commands.c`, and mod_sofia's `sofia.c`, `sofia_presence.c`, `mod_sofia.c`) are byte for byte the same as the v1.11.1 tag on GitHub.

| Place | What it shows |
|---|---|
| `sofia.c:4656`, `4914-4918` | chat is on by default when a profile is created; `enable-chat` is read at start and at a rescan |
| `sofia_presence.c:4770` | with chat off, the text is dropped before sign-in is even asked, and 202 is still sent |
| `sofia.c:1815` | `proxy-message` is handled before the chat check (not set on staging) |
| `sofia.c:3784-3789` | a rescan leaves existing gateways alone |
| `switch_xml.c:876` | `xml_disable_dtd` is a core global variable, read at every DTD parse |

**Behavior**

| Test | Result |
|---|---|
| Rows in the database only, then the new configuration plus `reloadxml` | no change: texts still delivered |
| Rescan of all five profiles while a call was up (done twice) | sound 1.0 both ways throughout, the gap between sound packets no longer than before (35/36 ms in the second run), registrations stayed, only the three gateway warnings in the log |
| Texts after the rescan, signed in and not, on `internal` and `apps` | all 202, none arrived, nothing processed in the log. Before: 407 then 202, and delivered |
| `global_setvar xml_disable_dtd=true` | the test entity is ignored at once; ordinary escapes such as `&amp;` still work |
| `reloadxml` with the variable cleared | comes back `true` from `vars.xml` |
| FusionPBX's own function that writes `vars.xml` | writes the new line too |
| `reloadxml`, `sofia.conf`, directory lookup, `modules.conf` with DTDs off | all load as before |
| Regression run, 24 checks, both settings on | 0 failed: registration; voicemail lamp on and off on `internal` and `apps`; busy lamp; presence; calls both ways between `apps` and `internal`; hold and resume; park on *5911 and pick-up; echo; a menu with a key sent as SIP INFO |
| Calls the demo organization's simulator made by itself after the change, out through `external` | went up as usual |
| Menu published through our agent's code with a new greeting | the engine loaded it, the greeting was heard, key 1 by INFO rang the right phone, sound both ways. The original menu was put back |
| The whole way back, then on again, with the kit's own files | works as written in (c) |

"Sound" is a tone made by the test script (1.0 means the full tone was heard).

**Does anything here depend on them?** No.
- Voicemail lamps, busy lamps and presence use NOTIFY, SUBSCRIBE and PUBLISH, not MESSAGE.
- FusionPBX's messages app is not installed. `mod_sms` is loaded with an empty chat plan.
- The Vox gateway only has a handler for a MESSAGE inside a call (`gateway/internal/sipua/ua.go:466`); nothing sends one.
- No XML that FusionPBX, the Vox agent or the engine writes has a DOCTYPE, ENTITY or ATTLIST: checked in `/etc/freeswitch`, the scripts, the cache and every database column on staging. `mod_xml_curl` is not loaded.

**Not proven**
- Nothing about the live engine was looked at. Step 1 is there for that.
- The IPv6 profiles were rescanned but not probed: staging's firewall guard blocks it, and it was left alone.
- That a *registered* trunk stays registered through a rescan: from the source only.
- That both settings survive a real restart: from the source, plus the `reloadxml` test for the DTD variable.
- No attack was tried. That the settings close the two flaws comes from the advisories and the source.
- Phones that use a WebSocket to `apps` were not part of the test; its ordinary SIP side was.

**Staging now:** both settings are on and it is healthy (28 registrations, 5 profiles running, firewall guard unchanged). Backups are in `/root/photon-changes/chat-off-20261222T223729Z` (from before the first change) and `...T224914Z`, and the kit is in `/root/photon-changes/chat-off-kit`.

## (g) Done on the live engine, 2026-12-22 22:59–23:00 UTC

- Both settings are on, applied exactly as in (a), no restart, no calls up. Six profiles (`apps`, `external`, `htc`, `internal` and two IPv6 ones), all `SAME` after their rescan, 8 registrations before and after.
- Probe: `ON` for all six before, `OFF` for all six after. `xml_disable_dtd` reads `true`, also after `reloadxml`.
- One correction to the kit: behind NAT the `htc` profile's BIND-URL shows the outside address, so `textprobe.py` now takes the `maddr` part when there is one. The file in `engine/live/chat-off/` is the corrected one, and the checksums in step 0 are of the files as they are now.
- Backup: CT 600, `/root/photon-changes/chat-off-20261222T225910Z`. Way back: (c).
- Not checked: an ordinary call by a person after the change, and a real restart.
