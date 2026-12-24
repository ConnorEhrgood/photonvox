# Upgrading what runs on an engine: FreeSWITCH, coturn, FusionPBX

Written 2026-12-22 for the December audit (VOX-B-1, DEP-2, DEP-4, DEP-6). **Part 1 was run on staging on 2026-12-23
(results in 1b and 1c; the whole report: the trial's `engine-upgrade.md`), and so were 1c, part 2 and `no-fax.sh`, with the scripts as they are here; nothing was run on the live engine.** Each command on CT 600 needs Connor's go, for that command. Until 2026-12-22 no document said how to upgrade any of these, and FreeSWITCH is built from
source here, so system updates never touch it.

| | Now | Goes to | Why | When |
|---|---|---|---|---|
| FreeSWITCH | 1.11.1 (`c2c5964`) | **1.11.5** (2026-12-08, `4bd5e80`) | a dozen flaws fixed in 1.11.2 and 1.11.3; `docs/ENGINE-CHAT-OFF.md` lists what is open now | staging first, then an evening of its own |
| coturn | 4.6.1 (Debian 12) | **4.19.2** (2026-11-18, `32d62f3`) | CVE-2026-73214 (anyone can use up the host's memory) and about twenty others; Debian has fixed none of them in 12 or 13 | `no-dtls` first, it closes the worst one; the new version later |
| FusionPBX | 5.5.12 | 5.7.2 (2026-12-17) | CVE-2026-151154 (9.8): an incoming fax call runs commands. Needs a fax number, and there is none | before anybody may have a fax number |

**Rules for all three.** One change per evening: never two of these together, and none on an evening when phones change over. Staging (CT 610)
first, with every check, and a day's wait. A weekday evening after the office closed; never Saturday night or Sunday morning. Someone at the
church with a cell phone. A fresh sealed engine backup the same day (`engine/live/backup_engine.sh`, DEPLOY.md P9). Never `sofia profile … restart`
(it hung an engine, SPIKES §2a). **Never dial 911, 9911, 933, 988, 112 or an N11 code as a test**, unless HTC has confirmed 933 and Connor is there.

## 1. FreeSWITCH 1.11.1 to 1.11.5

What it costs: phones are out for 3 to 4 seconds (measured on staging: 3.4 s until a phone can register, 4.7 s until a call has sound). Every call up
ends, and nobody can call in that time, 911 included. Phones on UDP need not sign in again. Phones on TCP or TLS must connect again by themselves, and
until then they are in the list but do not ring. `switch-files.sh` gets there by two things it does for this one restart: 1 second to stop instead of 45
(an engine that was up for 11 days did not stop within 45) and no 10-second sleep before the start. An ordinary `systemctl restart` took 18 s on an
engine that had just started, and takes up to a minute on one that was up for days.

### 1a. Build it, away from any engine

On a throwaway Debian 12 (a container or a chroot; never an engine):
```bash
scp engine/staging/build-switch.sh engine/live/switch-files.sh <builder>:/root/
ssh <builder> 'cd /root && bash build-switch.sh /root/out'
```
It compiles as the FusionPBX install script did, from tags that must still name the commits written in it: FreeSWITCH v1.11.5, sofia-sip v1.13.20
(1.11.5 needs that version), spandsp v3.1.2, libks v2.1.0. It writes `switch-1.11.5.tar.gz`, its SHA-256 (write it down), and the packages whose
libraries it is linked to. **New since 1.11.1, and to be installed on each engine first:** `libsrtp2-1`, `libminiupnpc17`, `libnatpmp1`
(FreeSWITCH took these three out of its own tree). Run through on 2026-12-23 on the runner, in a throwaway Debian 12: about 8 minutes.
**That result was not on an engine, and lacked `mod_say_es_ar`,** which the engines load; the script builds it since. The package on staging, and the one for the live engine
(1d), was built by the staging trial from the same four commits with the same options, all 54 modules.

### 1b. Staging (CT 610): what it showed on 2026-12-22 and 23

Staging runs 1.11.5 since 2026-12-23. **Nothing that worked on 1.11.1 stopped working.** The commands were those of 1d, with
`S() { ssh -i ~/.ssh/vox_staging root@10.10.0.60 "$@"; }`, `scripts/staging-check.sh` before and after, and `--target vox-staging`.

| Measured, 28 phones on UDP | No phone can register for | No call with sound for |
|---|---|---|
| `switch-files.sh`, 1.11.1 to 1.11.5 | **3.4 s** | **4.7 s** |
| `switch-files.sh back` | 3.3 s | 4.4 s |
| a build that does not come up, back by itself | 36 s (it was 127 s before this trial) | 38 s |
| `systemctl restart`, 10 minutes after a start | 18.5 s | 19.8 s |
| stopping alone, after 11 days up | 48.5 s | 49.8 s |

| Tested | 1.11.1 | 1.11.5 |
|---|---|---|
| Calls, hold, transfer, park, menus, ring groups, queue, conference, voicemail, lamps, four kinds of desk phone encryption | 68 of 68 | 68 of 68 |
| `scripts/staging-check.sh` | 31 of 31 | 31 of 31 |
| The app in Chromium (`prove-apps.sh` m1 and m2) | 8 of 9, 36 of 36 | 9 of 9, 35 of 36 (a race both versions have) |
| Publishing (`prove-publish.sh`) | 57 of 60 | 57 of 60, the same three, which are old |
| Calls in a row, four at a time | 1,355, all good | 5,574, all answered; 12 had a half second of sound below the limit |
| Trunks: one that registers, two found by name, settings reloaded during a call | work | work |

**What to know from it:**
- **Phones on UDP need not sign in again:** the engine keeps their registrations and lamps on disk. **A phone on TCP or TLS loses its connection and must connect
  again by itself.** Until then it does not ring, though it is still in the list. How long a Grandstream takes was not measured. Which transport Hickory's phones use, `switch-precheck.sh`
  says.
- **An engine started without `-nonat` was not rehearsed,** nor one that asks a STUN server for its address. `switch-precheck.sh` stops there.
- **A pinged trunk refuses calls, on both versions.** 35 seconds after a ping went unanswered, FreeSWITCH refused every call on that trunk without trying one; the same trunk
  without a ping carried calls all the time. `staging-check.sh`, `a1-check.sh`, `apps-profile.sh verify`, `gateway-probe.sh check` and `switch-precheck.sh` fail on one.
- On 1.11.1 a trunk whose name cannot be looked up at the start stays in `TRYING`; 1.11.5 tries again every 30 seconds. After going back, look at the trunks.
- `libsrtp2` now comes from Debian: its security updates matter for FreeSWITCH's encryption from now on.

**Not tested:** real desk phones, the real trunks, SIP over TLS, Firefox, Safari and the Android app, more than a day of running. No attack was tried: that the flaws are closed was
read in the source. So, still on staging, before the live engine: a few days without a crash; a real phone behind a home router, sound both ways; one app call each
way from Firefox, Safari and the Android app.

### 1c. Two settings for app calls: a step of its own, on another evening

The upgrade alone leaves three published flaws open, because 1.11.2 fixed them with settings that are off.

| Variable | Value | Closes | Tried on staging |
|---|---|---|---|
| `ice_verify_message_integrity` | `true` | GHSA-rc25-33hp-6mv2 (Critical): a stranger redirects an app call's sound | both on: app calls out, in, app to app and through the relay had sound both ways, **in Chromium only** |
| `rtp_dtls_client_cert_verify_mode` | `fingerprint`, never `full` | GHSA-8ghv-ccjr-4cx9 (High): a stranger takes over an app call's encryption | the same |

**Tried on staging on 2026-12-23 with both on:** calls out, in, app to app, hold, transfer, park and pickup, and through the relay, with sound both ways, in Chromium, Firefox 159
and WebKit 27.2 (Safari's engine on Linux, not Safari). And the settings do their work: a check with a wrong password was answered before and not after, and an app
whose certificate is not the one its call names got no sound, where without the setting it did.
**TEST REAL SAFARI AND THE ANDROID APP FIRST.** A browser that signs its checks in another way would get no sound, on a 911 call too. On staging, with both on: one call
each way from each of the two, with sound. Only then the live engine, never on the evening of the upgrade:
```bash
CT600 'bash /root/photon-changes/app-sound.sh check'                                     # both "off". On 1.11.1 `apply` refuses: it does not know them
CT600 'bash /root/photon-changes/app-sound.sh apply --target <hostname>'                 # no restart; new calls use them, calls that are up go on
```
Then one app call each way with sound, and one desk phone call. **Way back:** `app-sound.sh undo --target <hostname>`, at once and without a restart.
A new engine (`engine/staging/build.sh`) has both on from the start, so the three tests come before a customer's app uses it.

**These stay off, on every engine.** The checks named in 1b fail when a row sets one:

| Variable | Why |
|---|---|
| `rtp_auto_adjustment_wait_for_advertised_ms` | It is the advisory's answer to GHSA-cw2f-3w8g-4x9q (a desk phone's sound redirected at the start of a call). With its `3000`, **about 3 seconds of what a phone behind a router says are lost at the start of every call** (5 of 5 tries): such a phone names its private address, and its sound never comes from there. Hickory's phones are behind a router |
| `rtp_packet_not_advertised_reject_threshold` | harmless, and closes nothing without the other |
| `rtp_secure_media_inbound` | `false` was the stopgap for a crash that 1.11.5 has fixed. App calls work with it, but **a desk phone that offers encrypted sound only is refused (488)**, and one that offers both falls back to plain sound |

So GHSA-cw2f stays open. What helps instead: the firewall passing the audio ports only from the trunks and the customers' buildings.

### 1d. The live engine (CT 600), an evening of its own

Everything through `py`; `CT600() { ssh py "pct exec 600 -- bash -c $(printf %q "$1")"; }`. Each command that changes something needs Connor's go. The package is staging's own, so
the live engine gets the files that passed the tests; never compile on it.
```bash
# days before: the files, a look, the packages (nothing running changes)
ssh py 'mkdir -m 700 /tmp/sw && pct pull 610 /root/photon-changes/fs-upgrade-20261222/switch-1.11.5.tar.gz /tmp/sw/switch-1.11.5.tar.gz'
scp engine/live/{switch-files,switch-precheck,switch-aftercheck,app-sound}.sh py:/tmp/sw/
ssh py 'for f in /tmp/sw/*; do pct push 600 $f /root/photon-changes/$(basename $f); done; rm -r /tmp/sw'
CT600 'cd /root/photon-changes && sha256sum switch-1.11.5.tar.gz && hostname'          # 2e5b1fc6536b9c3f30f9cb6671c42704e832052cea18d494dde78debf473c8fd
CT600 'bash /root/photon-changes/switch-precheck.sh /root/photon-changes/switch-1.11.5.tar.gz'      # read only; the packages are missing, nothing else may say STOP
CT600 'apt-get install -s --no-install-recommends libsrtp2-1 libminiupnpc17 libnatpmp1'  # -s: only says what it would do. These three, libnss3 and libnspr4; no upgrade, no removal
CT600 'apt-get install -y --no-install-recommends libsrtp2-1 libminiupnpc17 libnatpmp1'
CT600 'bash /root/photon-changes/switch-precheck.sh /root/photon-changes/switch-1.11.5.tar.gz'      # now: no STOP at all. Read every LOOK
CT600 'bash /root/photon-changes/switch-files.sh check /root/photon-changes/switch-1.11.5.tar.gz'
# that evening: the backup (DEPLOY.md P9), then the state before, then the swap
CT600 'bash /root/photon-changes/switch-aftercheck.sh 1.11.1 /root/photon-changes/switch-state'
CT600 'bash /root/photon-changes/switch-files.sh install /root/photon-changes/switch-1.11.5.tar.gz --target <the hostname printed above>'
CT600 'bash /root/photon-changes/switch-aftercheck.sh 1.11.5 /root/photon-changes/switch-state'     # again after 10 minutes and the next morning
```
`install` refuses on another machine, while a call is up, and when a library or a module this engine loads is missing. Expected: `kept: the present files in
/root/photon-changes/switch-…` with the way back (write it down), `FreeSWITCH Version 1.11.5…`, every SIP profile running (`htc` among them), gateways as before, `XML DTDs
are off`. When a profile does not come up within 30 seconds it puts the old files back by itself and says FAILED. A connection lost meanwhile stops nothing: the run ends as it would
have, and what it said is in `log` in the kept folder. **Connection lost: run the same command again.** With the new files in place and FreeSWITCH running it does nothing and names the
folder that was kept; before 2026-12-23 it stopped the phones a second time and kept the new files under the name of the old ones. A call that begins before the last look for calls
stops it; that look now stands 5 milliseconds before the stop (it was 0.15 s, and a call that began in it was cut).

**Then, before anyone goes home:** every desk phone registered (the count from before), and **any phone on TCP or TLS called, not only looked up**; one ordinary call in to the main
number, one out, one between two phones, sound both ways on each; `*97`; the elevator phone (701) registered: look, never call from it; one app call each way;
`textprobe.py` says chat is OFF; PhotonVox: `manage drift` for Hickory is empty and the dashboard shows the engine up. Go back when any of these is not explained within 5 minutes.

**Way back** (any time, also when FreeSWITCH does not run at all; the same few seconds): the command `install` printed,
`CT600 'bash /root/photon-changes/switch-files.sh back /root/photon-changes/switch-<time> --target <hostname>'`. The configuration, the database and the
packages stay as they are: 1.11.1 does not use them. Settings from 1c do nothing on 1.11.1. If neither build comes up, that is a dead
engine: the restore (ENGINE.md, "Backup and restore"), and the church uses cell phones for 911 until it is back.

Afterward: `docs/LIVE-A.md` and `docs/ENGINE.md` get the date, and the scratch image is built again (`scratch.sh fetch-switch`, `build`). Keep the chat and DTD settings: they cost nothing,
and the way back needs them.

## 2. coturn

### 2a. First: no DTLS, and a memory limit

CVE-2026-73214 lets anyone who reaches UDP 3478 or 5349 use up memory with half-finished DTLS hellos, on the machine that carries the calls. The
apps never use DTLS: the gateway hands out `turn:` over UDP and TCP and `turns:` over TCP. Tried on the runner on 2026-12-22 with 4.6.1 and our
configuration: DTLS was answered on **both** ports; with `no-dtls` on neither, and TLS still worked.

`engine/coturn/install.sh` now writes `no-dtls` and `/etc/systemd/system/coturn.service.d/photonvox.conf` (`MemoryMax=256M`), and stops when coturn
still takes DTLS. Staging, then the live engine with the arguments of its first install (the header of `engine/live/coturn-live.conf`). It
restarts coturn (0.06 s without an answer on staging). **An app call through the relay goes silent and stays up until somebody hangs up,** so do it with no app call up; direct app calls and desk
phones are untouched. Check: one relayed call over UDP, one over TCP, one over TLS;
`scripts/staging-check.sh` says `coturn takes no DTLS`; on CT 600 `ss -lnup | grep 5349` shows nothing. Way back: `/etc/turnserver.conf.bak-a1-<time>`,
which the installer kept, and `rm -r /etc/systemd/system/coturn.service.d`; then `systemctl daemon-reload && systemctl restart coturn`.
The router should also stop forwarding UDP 5349 if it does (it should not: DEPLOY.md names TCP only).

### 2b. Then the version

```bash
engine/coturn/build.sh ~/coturn-out          # on the runner (Debian 12): the pinned commit, tried with our configuration, packed
```
It builds without the database drivers and without systemd's notify, so the service needs a drop-in. On the engine, staging first:
```bash
tar -C / -xzf /root/photon-changes/coturn-4.19.2.tar.gz && /opt/coturn/4.19.2/bin/turnserver --version
cat > /etc/systemd/system/coturn.service.d/version.conf <<'X'
[Service]
Type=exec
ExecStart=
ExecStart=/opt/coturn/4.19.2/bin/turnserver -c /etc/turnserver.conf --pidfile=
X
systemctl daemon-reload && systemctl restart coturn && sleep 2 && systemctl is-active coturn && journalctl -u coturn -n 20 --no-pager
```
Expected: `active`; four `Bad configuration format` warnings (`no-dtls`, `no-tlsv1`, `no-tlsv1_1`, `no-stun-backward-compatibility`: all four are the new
version's default) and one about `no-cli`. Seen on staging on 2026-12-23: 0.06 s without an answer, the three relayed calls with sound, and every address but the engine's own refused, as with 4.6.1. Then
the three relayed calls of 2a. **Way back:** `rm /etc/systemd/system/coturn.service.d/version.conf`,
`systemctl daemon-reload && systemctl restart coturn`: Debian's 4.6.1 is still installed and held.
Nobody updates this build but us: when coturn publishes an advisory, change `VERSION` and `COMMIT` in `build.sh` and do 2b again.

## 3. FusionPBX, and why nobody may have a fax number yet

CVE-2026-151154 runs commands from the caller's name on an incoming fax call. It needs a fax destination, and no engine has one. **So: no fax
number, no fax server and no fax extension on any engine until it runs FusionPBX 5.7.2 or later.** PhotonVox itself has no fax feature, and its login
on the engine cannot write FusionPBX's fax table (`engine/live/gate-rw.sql`). What is left is FusionPBX's own admin page, so the engine
itself refuses it, and is looked at:

- **`engine/live/no-fax.sh apply`** (staging, then CT 600 with Connor's go; no restart, no call is touched): the database refuses a new fax server
  from anybody, FusionPBX's own page included, and says why. `check` reads, `undo` refuses until this engine's FusionPBX is 5.7.2;
- `scripts/staging-check.sh` fails when staging has a fax server;
- `engine/live/a1-check.sh` and `scripts/inventory/setup.sh` print the count: 0 expected on the live engine.

A customer who asks for fax gets a separate fax service, not a fax number on this engine, until the upgrade.

**Any upgrade of FusionPBX brings back its own follow-me, page and ring group scripts,** in which a caller's name can add settings to a call: `gate-caller-name.sh check` afterward
(DEPLOY.md, "A caller's own name"). With a newer version its sums are unknown to the script, which then says so and changes nothing: the fix has to be made for that version first.

The FusionPBX upgrade itself (5.5.12 to 5.7.2) is **not written**: PhotonVox writes FusionPBX's tables directly, checked against 5.5.12
(`api/app/engine/defaults/fusionpbx-5.5.12.json`), and a new version can change them. It needs its own work: a scratch engine at 5.7.2, the golden
rows compared, every adapter test, and only then a runbook. The fix is also on FusionPBX's 5.5 branch after 5.5.12; taking only that commit may be
the shorter way. To decide when a customer needs fax, or when another flaw in 5.5.12 is open to us.
