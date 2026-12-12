# PhotonVox: the engines

What each FusionPBX instance runs, so a staging instance or a rebuild matches production exactly. Counts and versions only; the inventory
reports themselves (they name domains) stay out of git.

## Production: instance A (LXC 600 on Proxmox `py`, HTC's central office)

From the read-only inventory of 2026-11-13 (`scripts/inventory/`, ARCHITECTURE §17a):

| | |
|---|---|
| Debian | 12 (12.14) |
| FusionPBX | 5.5.12, installed with the FusionPBX install script |
| FreeSWITCH | 1.11.1 (release build of 2026-05-26) |
| PostgreSQL | 18 (18.4, from the PostgreSQL project's Debian repository) |
| Container | unprivileged LXC, 4 cores, 4 GB memory, 1 GB swap, 32 GB root disk on local LVM |
| SIP profiles | internal (5060), external (5080), `htc` (5082, the HTC trunk), and their IPv6 twins |
| NAT | FreeSWITCH autonat for SIP and RTP |
| Protection | fail2ban, FusionPBX's event guard, iptables policy DROP |

## Staging: `vox-staging` (Proxmox CT 610, 10.10.0.60)

Created by Connor on 2026-11-13: Debian 12, 2 cores, 2 GB memory, 10 GB disk (small on purpose: it shares the Proxmox root disk). SSH from the
runner: `ssh -i ~/.ssh/vox_staging root@10.10.0.60`.

**Staging never reaches a carrier** (Connor, 2026-11-13): no carrier gateways, never the HTC trunk, no public port forward, no gateway or trunk
credentials copied from production (production configuration may be copied for reference with its secrets left out). Connor's nftables guard
(`/etc/nftables.conf`, table `inet vox_guard`) drops everything to 172.30.254.0/24 (the HTC trunk) and new SIP (ports 5060–5099) to any public
address, IPv4 or IPv6. **Never change or disable it.** `scripts/staging-check.sh` proves it from the runner: the guard's rules are present, no
gateway exists but the SIPp upstream, and an INVITE from FreeSWITCH to a public address (a documentation address) is dropped. A SIPp upstream on
LXC 800 plays every carrier (Step 0.6).

### How it is built

`engine/staging/build.sh`, run once as root on a fresh container (the command is at its top; about 12 minutes, 9 of them compiling
FreeSWITCH; it refuses a container that already has an install). It is **the FusionPBX install script as it stood when production was installed**, with production's versions pinned:

| | Pinned to | Why |
|---|---|---|
| fusionpbx-install.sh | `1d4100b` (2026-05-18) | the script from 2026-05-18 to 2026-07-30; production's FusionPBX (5.5.12: 2026-06-25 to 2026-07-30) was installed in that window |
| FusionPBX | `0d7a986` on branch 5.5 (2026-07-30) | the last commit at version 5.5.12. Production's exact commit is not known (its install has no git metadata the inventory could read) |
| FreeSWITCH | tag `v1.11.1` (`c2c5964`) | the commit production's build reports |
| sofia-sip | 1.13.17 | the script's setting at `1d4100b` |
| libks, spandsp, FusionPBX's optional apps | the last commit before 2026-07-31 | the script clones them at their head; pinned to the same window |
| PHP | 8.2 (packages.sury.org) | the script's setting at `1d4100b` |
| PostgreSQL | 18 (apt.postgresql.org) | as production |

Changes to the script, all made by `build.sh` with `sed` so the diff is short and visible (`git diff` in `/usr/src/fusionpbx-install.sh`):
- **No recommended packages** (Connor's rule): `APT::Install-Recommends "0"` for every install, and `--no-install-recommends` on the script's own.
- **Unprivileged container:** the realtime scheduling lines of the FreeSWITCH service are commented out, as the install script itself does since
  `6794bc1` (2026-10-14); an unprivileged LXC refuses them.
- The sound tarballs are deleted once unpacked; the FreeSWITCH build objects are cleaned at the end (the sources stay in `/usr/src`).
- The admin's password, which the install prints, goes to `/root/vox-staging-admin.txt` (mode 600) and never into `/root/vox-build.log`.

Left as the script does it, like production: the iptables rules (legacy iptables, policy DROP; they sit beside Connor's nftables guard and do not
touch it, and `build.sh` checks the guard is unchanged at the end), fail2ban, FusionPBX's event guard, the SNMP daemon (community `public` on
every address; its port is closed by the iptables rules, but not to traffic from the host itself over `lo`, which is why A1's TURN relay has a
drop line: A1-PLAN §12.6), the single domain named after the container's address.

### Built

**Reset point:** Connor saved the fresh container (Debian 12, guard in place, nothing installed) as
`vzdump-lxc-610-2026_11_13-12_24_37.tar.zst` on `py`'s local storage (stop mode, 192 MB; the directory storage has no snapshots). He restores it
on request; a rebuild is then `build.sh` again.

**Second build, 2026-11-13: up.** On the reset container, the fixed `build.sh` ran in 8 minutes with no errors:
- FreeSWITCH `1.11.1-release+git~20260526T204126Z~c2c59645f6~64bit` (production's exact build), FusionPBX 5.5.12, PHP 8.2.35, PostgreSQL 18.7.
- Running: freeswitch, postgresql, nginx, php8.2-fpm, fail2ban, event_guard. SIP profiles `internal` (5060) and `external` (5080) and their IPv6
  twins, on 10.10.0.60. No `htc` profile, no gateway. The web login answers on 443. iptables policy DROP with 28 rules. 3.2 GB of the disk used.
- The guard was identical before and after. `scripts/staging-check.sh` passes: the guard's 3 rules are present, 0 gateways in FusionPBX and
  FreeSWITCH, an INVITE from FreeSWITCH to a public address was dropped by the guard, and a packet to the HTC trunk's network was dropped
  before leaving the container.
- The admin login is in `/root/vox-staging-admin.txt` on staging (root only), not in the log or in git.

**First build, 2026-11-13 (replaced):** The versions came out as planned:
FreeSWITCH reports production's exact build string (`1.11.1-release+git~20260526T204126Z~c2c59645f6~64bit`), FusionPBX 5.5.12, PHP 8.2,
PostgreSQL 18; the guard was unchanged (checked before and after); no gateway exists; 3.2 GB of the disk used. But the first `build.sh` set a
private umask around the whole install (meant only for the password file), so everything the install created outside the Debian packages is
readable by its owner only (18,540 files: FusionPBX's code and config, FreeSWITCH's configuration and sounds, systemd units, apt sources).
FreeSWITCH (running as `www-data`) cannot read `/etc/fusionpbx`, so it loads no SIP profiles. Repairing modes file by file would be guesswork
and not reproducible; the script is fixed (only the password file is made private) and needs a fresh container. fail2ban also failed to start
(its sshd jail started before rsyslog had written `auth.log`; the install says to reboot); the script now restarts it at the end.

Known differences from production, both minor releases the package repositories no longer serve at production's level: Debian 12.15 (production
12.14) and PostgreSQL 18.7 (production 18.4). Production gets the same on its next `apt upgrade`; matching them exactly would need old packages
from the archives, which is not worth it for staging.

### What is on it now

- Domains (2026-12-12): the install's own (`10.10.0.60`), `spike.vox.test` (written by FusionPBX's pages in the write-path spike, kept as
  the reference), `adapter.vox.test` (`engine/staging/prove-publish.sh`), `build.vox.test` (`build-test.sh`), `entry.vox.test`
  (`scripts/dev-stack.sh seed`), `a1.vox.test` (A1's L1/L2: `dev-stack.sh seed-a1`), `demo.vox.test` (the demo, published from production)
  and a copy of HUEPC's domain (`load_copy.py`, the takeover rehearsal). The spike's direct-write domain was removed. A domain a proof adds
  is removed at its end (`prove-add-domain.sh`: `addtest.vox.test`, +1 212 555 0900/0901, extensions 801/802).
- Gateways: two SIPp upstreams on LXC 800, `sipp-upstream` on 5070 (the spike's, by page) and on 5071 (the adapter's, PhotonVox-owned).
- The database role `photonvox_adapter`: select/insert/update/delete on the tables the adapter writes, insert on `v_domains`, select on
  `v_access_controls`, select/insert/update on `v_default_settings` (the adapter writes only its `email` rows), and (2026-11-14, for
  PhotonEntry's door-calls) select on six columns of `v_xml_cdr` (`xml_cdr_uuid, domain_uuid, caller_id_number, start_epoch, answer_epoch,
  end_epoch`; never its raw XML/JSON) and (2026-11-27, for the dashboard on the demo: `engine/staging/dashboard-grants.sql`) select on the
  dashboard's columns of `v_xml_cdr` and five columns of `v_voicemail_messages`; nothing else. Its password is on the runner in `~/.config/photonvox/staging-adapter.pass` (mode 600); the test phones'
  SIP passwords and PINs in `~/.config/photonvox/staging-secrets.json` (mode 600).
- **vox-agent 0.4.0 since 2026-12-12 04:39 UTC** (merged main `2da12ab`: A1 P8's gateway secret and `parked`, Step 5 WP3's monitoring facts
  and 7 s reads, engine/domain-add's `backup`, `domain/add`, `domain/remove`; "Staging now" below). Before it, the earlier history:
- **vox-agent** (`agent/install.sh root@10.10.0.60 ~/.ssh/vox_staging 10.10.0.60:8780`, the address it binds now): `/opt/vox-agent/vox_agent.py`, the unit
  `vox-agent.service` (as www-data, hardened), its secret in `/etc/vox-agent.env` (root:www-data 0640) and on the runner in
  `~/.config/photonvox/agent-10.10.0.60.secret` (reinstalled 2026-11-27 from the repository, twice: for `live`, the file before it kept beside it as
  `vox_agent.py.bak-20261127`, and again for check calls that leave no call record). It listens on the engine's localhost; the harness reaches it, and the database, through one SSH
  tunnel until the management network does.
- **Outgoing mail:** FusionPBX's `email` settings point at Mailpit on LXC 800 (`scripts/sipp.sh mailpit start`, SMTP 2525, API 8026), a sink
  standing in for Postmark; nothing leaves. Production instances get Postmark's SMTP through Platform → the instance's mail, then Apply.
- **Reached from LXC 800** (the build test's API and worker, standing in for the management network): PostgreSQL listens on 10.10.0.60 too,
  `pg_hba` admits only `photonvox_adapter` from 10.10.0.80, vox-agent binds 10.10.0.60:8780, and iptables admits 5432 and 8780 from 10.10.0.80
  only (saved with netfilter-persistent).

### Staging now: vox-agent 0.4.0 and adding domains (2026-12-12)

- **vox-agent 0.4.0 from merged main `2da12ab`**, installed with `agent/install.sh root@10.10.0.60 ~/.ssh/vox_staging ''
  cache/delete,check,door-calls,live,reloadacl,rescan,sound,status,backup,domain/add,domain/remove` at 04:39 UTC (before: 0.3.0 from A1's
  merge `aee07d4`, installed 03:35, which had P8 and WP3 but not the add-domain operations, and allowed every operation, `seed-domain` among
  them, by having no operations line). Before installing, the merged agent was checked to carry A1 P8 (the gateway secret limited to
  `live`; `parked` in `live`), Step 5 WP3 (`operations`, `domains_limited`, `calls` in `status`; 7 s reads) and engine/domain-add
  (`backup`, `domain/add`, `domain/remove`, OPT_IN); `agent/tests` 127 passed. `/etc/vox-agent.env` kept its secret, bind
  (10.10.0.60:8780) and both gateway lines exactly (checked by hash, never printed); the one new line is `VOX_AGENT_OPERATIONS=` above, the
  0.4.0 default list plus the three opt-in operations. **Staging only:** adding domains stays off on live-a until Connor's go (DEPLOY.md).
- After the restart `status` reports agent 0.4.0, FusionPBX 5.5.12 and those 11 operations; the gateway's secret reads `live` (A1's
  domain, `parked` present) and gets 404 for `status` and `backup`. Only vox-agent restarted: FreeSWITCH, coturn and vox-gateway kept
  their start times. `scripts/staging-check.sh` (from merged main) passed before and after (31 of 31 each time); the guard (`inet
  vox_guard`) was never touched (`/etc/nftables.conf` sha256 `efb1dbab…`, the live table the same apart from its counters).
- **The agent's state:** `/var/lib/vox-agent` (www-data, 0700): `domains` (the domains `domain/add` added; empty now) and `backups/`
  (each add-domain's `pg_dump -Fc`, about 11 MB on staging, mode 600; the newest 10 kept). Mind the disk: 10 GB, 5.3 GB free.
- **The before-and-after check:** `engine/staging/fingerprints.sh` prints one hash per table and domain over every table of FusionPBX's
  database (all columns, not only PhotonVox's ten), per-domain recordings folders, and `/etc/freeswitch`; call records, voicemail
  messages, queues and logs are left out because they change by themselves. Two runs 20 s apart on the idle engine were identical.
- **The proof:** `engine/staging/prove-add-domain.sh up | run | down`, a throwaway PhotonVox stack on LXC 800 (Compose project
  `photonvox-test-stgadd`, API on LXC 800's 127.0.0.1:18951 only, its database its own; never the production app) holding the staging
  instance with staging's adapter login and agent secret. **Run 2026-12-12 04:44-04:47 UTC, 24 of 24:** `manage add-domain` created `addtest.vox.test` in 4.8 s (vox-agent's backup 1.5 s,
  11 MB, mode 600; the domain row, 32 dial plans and 335 details; its recordings folders 0750 www-data; the agent lists it); every other
  domain and the engine's own rows byte-identical (all tables); again: "already added", nothing written. `manage publish`: version ready,
  the post-publish check 5 of 5 (both numbers reach the group and 801, premium blocked, 911 and 933 read, never dialed), `manage drift`
  0/0/0, eavesdrop and intercept off. SIPp calls from the upstream's address (LXC 800 ports 5141/6141/8941, clear of A1's) to both
  numbers: answered by voicemail (nobody registered). Every other domain still byte-identical. `manage unpublish` (98 rows), `manage
  remove-domain`: removed, the agent no longer lists it. The empty domain row it leaves (staging's adapter login may not delete domains;
  live-a's `photonvox_rw` under gate-rw-scope may) and the proof's 2 call records were deleted as postgres, by id, and the empty voicemail
  folders FusionPBX made (801, 9901). **After: the whole engine byte-identical to the fingerprint taken before** (every table but the
  volatile ones, every recordings folder, /etc/freeswitch). Not shown by staging: the scoped write role's path (staging has no
  `photonvox_managed_domain`; the scratch proof covers it), and a recording or registration in the new domain.
  **First attempts overlapped:** two copies of this task ran the proof at once (04:40-04:43; one was killed mid-run with the domain
  added). Their adds, publishes and removes interleaved; the guard held (an add on a domain the other had just added answered "already
  added"; a remove while it held a phone system was refused, nothing removed). Cleaned up with `manage remove-domain`, the engine checked
  byte-identical to the before-fingerprint, then the run above alone. The script now takes a lock (one run at a time).
- **`engine/staging/prove-publish.sh` on 0.4.0 (2026-12-12 05:14-05:18 UTC, in A1's window): 60 of 60.** The demo's carrier
  (`vox-demo-sim-carrier-1`, host network: 5071 and media 6000-6006) was stopped for it and started again after; the demo was back to
  22 registrations within a minute. Mind two side effects of `acl_off` and `publish --upstreams`: the providers node 10.10.0.80/32 comes
  back with the same uuid but a new `insert_date`, and the sipp-upstream gateway `895b6ff4…` gets a new `update_date`. Both were set back
  to their earlier values (2026-11-27 21:28:10.149839+00; checked against the before-fingerprint's hash), after which every engine row and
  every domain but `adapter.vox.test` (the proof's own) matched the 04:36 fingerprint. `acl_off` also regenerates
  `/var/cache/fusionpbx/configuration.acl.conf`, which had been stale since 2026-11-27: FreeSWITCH now loads A1's `photonvox-local` list
  (127.0.0.1/32, in the database since 04:03) as well; the providers list's live entries are unchanged (10.10.0.80/32 only).
- **Undo:** `/root/vox-agent-backup-20261212/` on CT 610 holds the previous `vox_agent.py` (0.3.0), `vox-agent.service` and
  `/etc/vox-agent.env` (root, 0700). `cp -a /root/vox-agent-backup-20261212/{vox_agent.py,vox-agent.service,vox-agent.env}` back to
  `/opt/vox-agent/`, `/etc/systemd/system/` and `/etc/`, then `systemctl daemon-reload && systemctl restart vox-agent` (tell A1 first).
  Without the files: `agent/install.sh … '' cache/delete,check,door-calls,live,reloadacl,rescan,sound,status` switches adding domains off
  and keeps 0.4.0. `/var/lib/vox-agent` may stay (the old agent never reads it).

## The demo on staging (2026-11-27; docs/DEMO.md)

- **On CT 610, from `engine/staging/demo/`** (installed by `scripts/demo-sim.sh up`, removed by `remove`): `vox-demo-sim-route.service`
  (the route to the simulated phones' network, `172.31.61.0/29 via 10.10.0.80`) and `vox-demo-voicemail-tidy.timer` (every 15 minutes:
  the demo domain's messages marked listened to after an hour, one in five after three days, removed after 14 days). Nothing else of the
  demo is on the engine but the domain `demo.vox.test`, which PhotonVox writes.
- **What the engine does, found while building the simulator** (true of FusionPBX 5.4 as built here, so of the live engine too unless noted):
  - A request from an address in the `providers` list is never challenged and lands in the public context, whatever its From says: a
    phone cannot be simulated from the carrier's address.
  - An extension rings 30 s (`call_timeout`) before its voicemail; the voicemail greeting is about 13 s before the tone.
  - A registration lasts what the phone asks (the simulator: 600 s, renewed every 300 s).
  - FusionPBX imports call records about once a minute. Its `duration` is the `billsec`. What it writes: answered `answered`; the caller
    gave up `missed`, `missed_call`, `ORIGINATOR_CANCEL`; a menu, then a group, then the caller hangs up while it rings: `missed` with a
    `billsec` (the menu answered); a voicemail box reached: `voicemail`, `missed_call`, and `voicemail_message` only when a message was
    left (so a caller who hangs up in the greeting is `voicemail` without a message); phone to phone `local`, `cancelled` when not
    answered; out through the carrier: the caller is the site's caller ID; a page: one `outbound` record to the page's extension and a
    record with no direction for each member. The dashboard reads them accordingly (`api/app/dashboard.py`).
  - A call with no audio is ended by FreeSWITCH after 300 s.
  - **A ring group that rings one after another** got `ring_group_call_timeout` = the document's seconds, which FusionPBX applies to the
    whole group: only the first member ever rang. Fixed 2026-11-27 (the timeout is seconds × members); proven on staging (second member
    answers after 15 s, third after 30 s). Not deployed; HUEPC has no such group.
  - **Publish check calls left a call record each** (caller 2125550000, not answered), which the dashboard counted as missed calls. The
    agent now sets `process_cdr=false` on them, and the dashboard leaves the old ones out.
- **SIPp 3.6.1 (Debian 12):** no field inside `[authentication …]` (the whole keyword goes in the `-inf` line); `-recv_timeout` applies to
  whichever `recv` is waiting; a distinct `-mp` for each concurrent call with audio. Scenarios are generated by `sim/scenarios.py`.

## Scratch engines (LXC 800; since 2026-12-12)

Disposable FusionPBX engines for what must never run on live-a or on staging's demo: `upgrade.php --defaults`, adding domains, the
write role's grants, the restore drill. `engine/scratch/` (the commands are at the top of `scratch.sh`):

- **The image** `photonvox-scratch-engine:5.5.12` (1.4 GB): Debian 12, PostgreSQL 18 (PGDG, 18.7), PHP 8.2 (sury), FusionPBX `0d7a986`
  and its four optional apps at the same pins as `engine/staging/build.sh`, the install script's own templates at `1d4100b`, and
  **FreeSWITCH 1.11.1 copied from staging** (`scratch.sh fetch-switch`: production's build, `c2c5964`; binaries, modules, libraries and
  8 kHz sounds only, no configuration and no secret) instead of compiled. `engine/scratch/install.sh` runs the install script's database and
  finishing steps (schema, the install domain `192.0.2.10`, `--defaults` twice, permissions) while the image is built.
- **FreeSWITCH must run during the install** (found 2026-12-12): FusionPBX's switch app fills its `switch` settings (storage, voicemail,
  scripts and recordings folders) from FreeSWITCH's event socket when `--defaults` runs. The first image ran it without FreeSWITCH: the
  settings stayed empty, voicemail had no folder and `--defaults` made no folder at all. Fixed; every result below is from the fixed image.
- **Running:** `scratch.sh up <name> <pg port> <agent port>` gives a fresh engine (`vox-scratch-<name>`, network `vox-scratch`, ports on
  LXC 800's localhost only), FreeSWITCH and this repository's vox-agent as www-data, PostgreSQL admitting only `photonvox_*` roles by
  password. `scratch.sh net` makes a network with fixed addresses (the call proof: `vox-scratch-calls`, 172.31.62.0/24) or an internal one
  with no way out (the restore drill: `vox-scratch-drill`). Everything is labeled `com.photonvox.owner=vox-scratch`; `scratch.sh clean`
  removes ours, never anything else; no global prune. LXC 800 had 4.2 GB free with the image built.
- **Never a carrier:** no scratch engine has a real gateway. The call proof's only gateway is the SIPp upstream on its own network; the
  drill's target is on an internal network and its restored gateways are switched off.

## A new domain: FusionPBX's `--defaults` and PhotonVox's domain-scoped add (2026-12-12)

**What `upgrade.php --defaults` writes for a brand-new domain** (FusionPBX 5.5.12, run as www-data as vox-agent ran it;
`engine/scratch/record-defaults.sh`): 32 dial plans and 335 details in the new domain (31 in its context, `conf-xfer` in
`conf-xfer@<domain>`), its recordings folders (`/var/lib/freeswitch/recordings/<domain>` and `…/archive`, 0750 www-data), 33 rows of
FusionPBX's change log (`v_database_transactions`, no domain), and nothing else, except that **every run touches `update_date` of every
domain's `domain-variables` dial plan**. Two new domains and the install domain hold the same rows but for the domain's id and name, each
dial plan's own id, and six random 8-digit PINs (page, page-extension, eavesdrop, recordings, DISA, ring-group-forward). FusionPBX decides
which standard dial plans a domain lacks by its app uuid.

**The contract.** Those rows, recorded from FusionPBX itself and marked where they differ per domain, are
`api/app/engine/defaults/fusionpbx-5.5.12.json`, pinned by its sha256 in `api/app/engine/defaults.py`. PhotonVox builds a new domain's rows
from it (ids derived from the domain and the app uuid, a fresh PIN per dial plan) and writes them through the adapter, in that domain only.
A FusionPBX upgrade is noticed: vox-agent 0.4.0 reports FusionPBX's version in `status`, and a version without a reviewed contract
refuses adding domains. To review a new version: a scratch engine at it, `record-defaults.sh`, then `defaults_contract.py check` (the
differences, in words) and `record`, then pin the new file's sha256. Not written by PhotonVox, on purpose: the change-log rows (PhotonVox
audits its own writes) and the per-run `update_date`. Voicemail folders are made by FusionPBX's voicemail as it records (`mkdir -p`).

**Proved** (scratch engine `ab`, `engine/scratch/ab_calls.py`, 2026-12-12): one domain seeded by `--defaults`, one added by PhotonVox as
`photonvox_rw` under the live engine's grants, the staging test phone system published to each, then the same 23 checks in each, all
the same and as expected: the post-publish check 7 of 7, 911 and 933 read 4 of 4 (never dialed), two SIPp phones register, 301 calls 302,
a national call reaches the upstream with the right number and caller ID, premium refused with nothing sent, the main number in its three
forms reaches the menu, key 1 rings both desk phones, an unregistered user's number reaches voicemail and the message is stored, park
`*5900` into the domain's own lot, voicemail `*97` and `*99301`, recordings `*732`, eavesdrop `*33302` (switched off by the publish) never
reached, the recordings folders 0750. And `engine/scratch/defaults_contract.py check` on a domain added by PhotonVox: no difference.

**What `--defaults` does to the domains already on an engine** (a copy of HUEPC from the takeover's export of 2026-11-13, loaded with
`engine/staging/load_copy.py`; `engine/scratch/defaults-twice.sh`):

| Run | HUEPC | The other domain (the install's) | No domain |
|---|---|---|---|
| First | **31 dial plans added** (327 details): enabled among them eavesdrop `*33`, intercept `**` and `*8`, page-extension `*8<ext>`, park `*5900`-`*5999`, wake-up `*925`, speed dial `*0`, `*800`, `*75`, call screen, user record, caller ID and hold music defaults, domain-variables; 15 more disabled. **28 details changed** (`dialplan_detail_enabled` empty to true) in Emergency-911 (12), HTC-7248257313 (12, retired) and Block-premium-and-Caribbean (4, retired). **10 voicemail boxes changed** (`voicemail_recording_instructions` and `…_options` empty to true). Folders: recordings and archive, `voicemail/default/<domain>` and one per box with voicemail on (7) | 1 dial plan: `update_date` | 32 change-log rows |
| Second | 1 dial plan: `update_date` (its new domain-variables) | 1 dial plan: `update_date` | nothing |

So a second run changes nothing but bookkeeping, but **a first normalization run on live-a is not safe as it is**: it would switch on
eavesdrop and intercept (and paging, park, wake-up...) for HUEPC's phones, since PhotonVox does not manage those features on a domain taken
over in place; it would mark HUEPC "changed" (the voicemail boxes are PhotonVox's rows as adopted; the route details are watched hand-built
rows); and the dial plan details of the live 911 route would change (FreeSWITCH reads the XML, which does not change, but the row does).
Run as root, as FusionPBX's upgrade instructions say, it may also rewrite php-fpm's unit and restart it, and edit nginx's site, when they
lack what it expects (`core/upgrade/upgrade.php`, `update_php_fpm`). The copy is from before the protections (2026-11-14): the
protections' own rows are PhotonVox's and are written as the builder writes them (details enabled, boxes with both columns set), so they
would not change. A fresh export (docs/DEPLOY.md, R1) lets this run again on today's HUEPC.

## Backup and restore (BUILD-GUIDE Step 2; 2026-12-12)

- `engine/live/backup_engine.sh <out dir> [<certificate>]`, on an engine as root: `pg_dump -Fc` of the FusionPBX database, a tar of
  FusionPBX's and FreeSWITCH's configuration, voicemail and faxes, recordings and greetings, the Lua scripts, and what runs beside
  FusionPBX (vox-agent, the firewall's saved rules, fail2ban's local settings, WireGuard, nginx's site and certificates, PhotonConsole's
  shim), and a MANIFEST (versions, counts, sizes, sha256, seconds). With the suite's backup certificate both parts are sealed as they
  stream (openssl cms, as `backup-host.sh`); the private key is never on the engine.
- `engine/live/restore_engine.sh <backup> [--key --cert] [--keep-gateways] [--start]`, on the target as root: checks the parts against
  the MANIFEST, stops FreeSWITCH, restores the whole database (the roles its grants and row-level policies name are made first, without a
  login), **switches every gateway off** unless `--keep-gateways` (a real recovery onto the engine's own address only), puts the files back,
  gives FusionPBX's login its restored password, empties the cache, starts FreeSWITCH, and prints the counts against the MANIFEST.
- **The drill, run 2026-12-12** (`engine/scratch/restore-drill.sh`): from scratch engine `hue` (the HUEPC copy, the live roles and grants,
  two greetings and a voicemail file) to a fresh engine on an internal network. Backup 1.5 s (dump 0.24 s, files 0.06 s; 1.5 MB dump and
  0.4 MB of files, sealed), moved 0.8 s, a fresh engine 2.2 s, restore 8.2 s (database 1.9 s, files 0.4 s, FreeSWITCH 4.8 s); 31.5 s in
  all. Every row of every table the same as the source's but `v_gateways.enabled`, every backed-up file the same, every count as in the
  MANIFEST, 0 pg_restore errors, four SIP profiles running, no gateway, the menu answers, an extension reaches its voicemail, a call out
  fails INVALID_GATEWAY.
- **What scales with live-a:** the database was 4.2 MB as a dump on 2026-11-14 (it grows with call records); the voicemail and recordings
  are not known here (docs/DEPLOY.md, R2 reads them). A full dump is read-only for FusionPBX and takes about a second at that size.
- **Not done:** the nightly encrypted engine backup (a cron on CT 600 or a pull from the Vultr host, sealed to the suite's certificate,
  kept on the NAS): a production change, proposed in docs/DEPLOY.md; and a rebuild onto a Proxmox container (Step 2's "onto the staging
  LXC"): staging serves the demo, and a new container is Connor's to make.

## HUEPC under PhotonVox: what it reproduces, watches, and does not see (2026-12-12)

From the takeover's export (2026-11-13) and its adoption (`engine/live/coverage.py`): of HUEPC's rows, PhotonVox **manages** 47 (10
extensions, 10 voicemail boxes, 4 numbers and their 4 public dial plans, the menu, its 5 options and its dial plan, 12 details: a publish
writes them, the drift check compares PhotonVox's columns) and **watches** 72 hand-built ones (7 dial plans, 65 details, compared by hash;
5 of the dial plans are now managed by the protections as retired). **Not seen** by either: the 2 recordings (the menu's greetings, their
rows and files), 1 FusionPBX user and its link to an extension. HUEPC **lacks 31 of FusionPBX's 32 standard per-domain dial plans** (it has
`recordings` only): park, paging and the other feature codes of a domain FusionPBX or PhotonVox makes do not exist there.

Closed in code (2026-12-12): the drift check now **lists dial plans, menu options, group members and voicemail boxes added by hand** (as
it listed extensions, groups, menus and numbers; listed, never touched, and not a change of state), knowing the rows that were there at
the takeover and FusionPBX's standard dial plans; it **reports the domain's own row** switched off, renamed or missing (a change); and,
once `manage watch-outside <organization>` keeps a baseline, it reports **the engine's global dial plans and the domain's recordings**
changed, removed or added (a change). Still not seen: the recordings' audio files, FusionPBX users, people's voicemail greetings and
messages, follow-me and forwarding (left to the users on purpose), the domain's settings (`v_domain_settings`), phone provisioning in
FusionPBX, and engine-wide settings, profiles and access lists. What a publish would not reproduce if it were lost: the 72 hand-built
rows (Emergency-911 among them; PhotonVox's own emergency route would then carry 911, with the same caller IDs since the protections),
the menu's settings the document has no words for (direct dial, its short greeting, 5 s timeout, 3 tries, ringback), the numbers' hold
music, the extensions' caller ID names, hold music and 701's ring time, and the greetings' audio (in the engine backup only).
