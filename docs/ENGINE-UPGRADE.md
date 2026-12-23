# Upgrading what runs on an engine: FreeSWITCH, coturn, FusionPBX

Written 2026-12-22 for the December audit (VOX-B-1, DEP-2, DEP-4, DEP-6). **Part 1 was run on staging on 2026-12-23
(results in 1b and 1c); parts 2 and 3 were not, and nothing was run on the live engine.** Each command on CT 600 needs Connor's go, for that command. Until 2026-12-22 no document said how to upgrade any of these, and FreeSWITCH is built from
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
(FreeSWITCH took these three out of its own tree). Run through on 2026-12-23 on the runner, in a throwaway Debian 12: about 8 minutes. The
result starts there with a small configuration of its own, a SIP profile and 30 modules; it has not been on an engine.

### 1b. Staging (CT 610)

The production demo runs on CT 610: tell whoever shows it, and get Connor's go for the minute.
```bash
S() { ssh -i ~/.ssh/vox_staging root@10.10.0.60 "$@"; }
scp -i ~/.ssh/vox_staging engine/live/switch-files.sh out/switch-1.11.5.tar.gz root@10.10.0.60:/root/
S 'sha256sum /root/switch-1.11.5.tar.gz'                                                   # as the build printed it
S 'apt-get install -y --no-install-recommends libsrtp2-1 libminiupnpc17 libnatpmp1'
S 'bash /root/switch-files.sh check /root/switch-1.11.5.tar.gz'                            # read only: "nothing is missing here"
scripts/staging-check.sh                                                                   # before
S 'bash /root/switch-files.sh install /root/switch-1.11.5.tar.gz --target vox-staging'
```
Expected: `kept: the present files in /root/photon-changes/switch-…` with the way back, then `FreeSWITCH Version 1.11.5…`, every SIP profile
running, gateways as before, `XML DTDs are off`. When a profile does not come up within 30 seconds it puts the old files back by itself and
says FAILED (tried on staging with a broken build: phones out for 36 s in all). A connection lost meanwhile stops nothing: the run ends as it would have, and what it said is in `log` in the kept folder.

Then all of it, before anyone thinks about the live engine:
1. `scripts/staging-check.sh`, `engine/staging/apps-profile.sh verify`, `python3 engine/live/chat-off/textprobe.py` on CT 610: chat is OFF on
   every profile (1.11.3 also adds `enable-chat-api-proto`, off by default; leave it alone).
2. Desk phones: `engine/staging/build-test.sh`, `engine/staging/protect-calls.sh`, `engine/staging/takeover-calls.sh`: calls in, out and inside, menus,
   ring groups, voicemail, park, doors.
3. The app: `engine/staging/prove-apps.sh` and the harness's proofs (A1-PLAN §14), from Chrome, Firefox, an iPhone's browser and the Android
   app; one call relayed only (TURN); hold, transfer, park, digits.
4. A real phone behind a home router (not on the colo's network): sound both ways, and a call that starts with the engine speaking first.
5. A day of the demo organization's own calls, then `freeswitch.log` for `ERR` and `CRIT` lines that were not there before, and memory
   (`systemctl status freeswitch`).

### 1c. The settings the upgrade does not switch on

1.11.2 fixed three advisories by adding settings that are off. They are global variables: a FusionPBX row and a line in `vars.xml` each, as
`xml_disable_dtd` (ENGINE-CHAT-OFF.md, step 9), then `global_setvar`. New calls read them. One at a time, on staging, with step 1b's calls after each:

| Order | Variable | Value | Closes | What could break |
|---|---|---|---|---|
| – | `rtp_secure_media_inbound` | **leave it off** (`false` was the stopgap for 1.11.1) | nothing more on 1.11.5 | tried on staging on 2026-12-23: app calls work with it. A desk phone that offers only encrypted sound is refused with 488; one that offers both falls back to plain sound |
| 1 | `ice_verify_message_integrity` | `true` | GHSA-rc25-33hp-6mv2 | app calls only. A browser that signs its checks wrongly gets no sound: none is known |
| 2 | `rtp_dtls_client_cert_verify_mode` | `fingerprint` (never `full`) | GHSA-8ghv-ccjr-4cx9 | app calls only |
| – | `rtp_auto_adjustment_wait_for_advertised_ms` with `rtp_packet_not_advertised_reject_threshold` | **leave both off** (the advisory's test values are `3000` and `5`) | GHSA-cw2f-3w8g-4x9q | **desk phones behind a router,** as Hickory's are. Such a phone names its private address, and its sound never comes from there. Tried on staging on 2026-12-23: with the first one on, the phone was not heard for the first 3 seconds, in 5 of 5 calls; the second one alone does no harm and does not close the flaw. What helps instead: the firewall passing the audio ports only from the trunks and the customers' buildings |

### 1d. The live engine (CT 600), an evening of its own

Everything through `py`; `CT600() { ssh py "pct exec 600 -- bash -c $(printf %q "$1")"; }`.
```bash
# the day before: the file and the three libraries (nothing running changes)
scp engine/live/switch-files.sh out/switch-1.11.5.tar.gz py:/tmp/
ssh py 'for f in switch-files.sh switch-1.11.5.tar.gz; do pct push 600 /tmp/$f /root/photon-changes/$f; rm /tmp/$f; done'
CT600 'cd /root/photon-changes && sha256sum switch-1.11.5.tar.gz && hostname && df -h /'
CT600 'apt-get install -y --no-install-recommends -s libsrtp2-1 libminiupnpc17 libnatpmp1'    # -s: look what it would do: these three, libnss3 and libnspr4; no upgrade, no removal
CT600 'apt-get install -y --no-install-recommends libsrtp2-1 libminiupnpc17 libnatpmp1'
CT600 'bash /root/photon-changes/switch-files.sh check /root/photon-changes/switch-1.11.5.tar.gz'
# that evening: the backup (DEPLOY.md P9), then what is true before
CT600 'fs_cli -x "sofia status"; fs_cli -x "show registrations count"; fs_cli -x "show channels count"; systemctl show freeswitch -p Restart'
CT600 'bash /root/photon-changes/switch-files.sh install /root/photon-changes/switch-1.11.5.tar.gz --target <the hostname printed above>'
```
`install` refuses on another machine, while a call is up, and when a library or a module this engine loads is missing. Expected as on staging,
with `htc` among the profiles and the registrations back within a few minutes.

**Then, before anyone goes home:** every desk phone registered (the count from before); one ordinary call in to the main number, one out, one
between two phones, sound both ways on each; `*97`; the elevator phone (701) registered: look, never call from it; one app call each way;
`textprobe.py` says chat is OFF; PhotonVox: `manage drift` for Hickory is empty and the dashboard shows the engine up. The settings of 1c go on
another evening, in the order staging proved.

**Way back** (any time, also when FreeSWITCH does not run at all; the same few seconds): the command `install` printed,
`CT600 'bash /root/photon-changes/switch-files.sh back /root/photon-changes/switch-<time> --target <hostname>'`. The configuration, the database and the
three libraries stay as they are: 1.11.1 does not use them. Settings from 1c do nothing on 1.11.1. If neither build comes up, that is a dead
engine: the restore (ENGINE.md, "Backup and restore"), and the church uses cell phones for 911 until it is back.

Afterward: `engine/staging/build.sh` still builds 1.11.1 (`FREESWITCH_TAG`). Change it, the scratch image's copy (`scratch.sh fetch-switch`) and
`docs/ENGINE.md` in the same week, or the next engine starts with the old flaws. Keep the chat and DTD settings: they cost nothing.

## 2. coturn

### 2a. First: no DTLS, and a memory limit

CVE-2026-73214 lets anyone who reaches UDP 3478 or 5349 use up memory with half-finished DTLS hellos, on the machine that carries the calls. The
apps never use DTLS: the gateway hands out `turn:` over UDP and TCP and `turns:` over TCP. Tried on the runner on 2026-12-22 with 4.6.1 and our
configuration: DTLS was answered on **both** ports; with `no-dtls` on neither, and TLS still worked.

`engine/coturn/install.sh` now writes `no-dtls` and `/etc/systemd/system/coturn.service.d/photonvox.conf` (`MemoryMax=256M`), and stops when coturn
still takes DTLS. Staging, then the live engine with the arguments of its first install (the header of `engine/live/coturn-live.conf`). It
restarts coturn: relayed app calls end, desk phones are untouched. Check: one relayed call over UDP, one over TCP, one over TLS;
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
version's default) and one about `no-cli`. Then the three relayed calls of 2a. **Way back:** `rm /etc/systemd/system/coturn.service.d/version.conf`,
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

The FusionPBX upgrade itself (5.5.12 to 5.7.2) is **not written**: PhotonVox writes FusionPBX's tables directly, checked against 5.5.12
(`api/app/engine/defaults/fusionpbx-5.5.12.json`), and a new version can change them. It needs its own work: a scratch engine at 5.7.2, the golden
rows compared, every adapter test, and only then a runbook. The fix is also on FusionPBX's 5.5 branch after 5.5.12; taking only that commit may be
the shorter way. To decide when a customer needs fax, or when another flaw in 5.5.12 is open to us.
