# PhotonVox: the engines

What each FusionPBX instance runs, so a staging instance or a rebuild matches production exactly. Counts and versions only; the inventory
reports themselves (they name domains) stay out of git.

## Production: instance A (LXC 600 on Proxmox `py`, HTC's central office)

From the read-only inventory of 2026-11-13 (`scripts/inventory/`, ARCHITECTURE §17a); what PhotonVox has put on it since is in `docs/LIVE-A.md`:

| | |
|---|---|
| Debian | 12 (12.14) |
| FusionPBX | 5.5.12, installed with the FusionPBX install script |
| FreeSWITCH | 1.11.1 (release build of 2026-05-26) until the upgrade to 1.11.5 ("Upgrading FreeSWITCH" below; put the date here once it is done) |
| PostgreSQL | 18 (18.4, from the PostgreSQL project's Debian repository) |
| Container | unprivileged LXC, 4 cores, 4 GB memory, 1 GB swap, 32 GB root disk on local LVM |
| SIP profiles | internal (5060), external (5080), `htc` (5082, the HTC trunk), and their IPv6 twins |
| NAT | FreeSWITCH autonat for SIP and RTP |
| Protection | fail2ban, FusionPBX's event guard, iptables policy DROP. Since 2026-12-22 SIP text messages are off on every profile and XML DTDs are off (`docs/ENGINE-CHAT-OFF.md`), a stopgap until FreeSWITCH 1.11.5 |
| The PhotonVox app (A1), Telnyx, vox-agent | installed since 2026-12-20: the `apps` profile, vox-gateway, coturn, the `telnyx` trunk, vox-agent 0.6.0. **What, which version, from which file: `docs/LIVE-A.md`** |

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
| FreeSWITCH | tag `v1.11.5` (`4bd5e80`) | the engines' version since the upgrade below. The tags are not signed, so `build.sh` checks each one against its commit |
| sofia-sip | 1.13.20 (`32d723d`) | 1.11.5 refuses an older one |
| spandsp | tag `v3.1.2` (`8a1ca58`) | 1.11.2 and later need 3.1.1 or newer (`libspandsp.so.4`) |
| `libsrtp2-dev`, `libminiupnpc-dev`, `libnatpmp-dev` | Debian's | FreeSWITCH no longer carries its own copies (1.11.4, 1.11.5); the script at `1d4100b` does not install them, `build.sh` does |
| libks, FusionPBX's optional apps | the last commit before 2026-07-31 | the script clones them at their head; pinned to the same window |
| PHP | 8.2 (packages.sury.org) | the script's setting at `1d4100b` |
| PostgreSQL | 18 (apt.postgresql.org) | as production |

Changes to the script, all made by `build.sh` with `sed` so the diff is short and visible (`git diff` in `/usr/src/fusionpbx-install.sh`):
- **No recommended packages** (Connor's rule): `APT::Install-Recommends "0"` for every install, and `--no-install-recommends` on the script's own.
- **Unprivileged container:** the realtime scheduling lines of the FreeSWITCH service are commented out, as the install script itself does since
  `6794bc1` (2026-10-14); an unprivileged LXC refuses them.
- The sound tarballs are deleted once unpacked; the FreeSWITCH build objects are cleaned at the end (the sources stay in `/usr/src`).
- **SIP text messages and XML DTDs off** at the end (`docs/ENGINE-CHAT-OFF.md`; since 2026-12-22): a row on every SIP profile, a row in Variables, the
  line in `vars.xml`, and a restart of the new engine's FreeSWITCH. The build stops with FAIL when FreeSWITCH does not have both. *This part was
  written after the last real build: watch it on the next one.*
- The admin's password, which the install prints, goes to `/root/vox-staging-admin.txt` (mode 600) and never into `/root/vox-build.log`.

Left as the script does it, like production: the iptables rules (legacy iptables, policy DROP; they sit beside Connor's nftables guard and do not
touch it, and `build.sh` checks the guard is unchanged at the end), fail2ban, FusionPBX's event guard, the SNMP daemon (community `public` on
every address; its port is closed by the iptables rules, but not to traffic from the host itself over `lo`, which is why A1's TURN relay has a
drop line: A1-PLAN §12.6), the single domain named after the container's address.

### Upgrading FreeSWITCH (staging: 1.11.1 to 1.11.5, 2026-12-23)

The procedure is `docs/ENGINE-UPGRADE.md`, part 1. Never `make install` on a running engine, which is what FusionPBX's install script would do.
Staging runs 1.11.5 since 2026-12-23. **Phones were out for 3 to 4 seconds**, and as long for the way back; 36 seconds when a build that does not come
up is taken back by itself. Phones on UDP keep their registration and lamps across a restart; phones on TCP or TLS stay in the list but cannot be
reached until they connect again. The scratch image takes its FreeSWITCH from staging: `scratch.sh fetch-switch` and `build` again, or its
proofs run on the old version.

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

- **FusionPBX's follow-me, page and ring group scripts with the caller's name cleaned** (`gate-caller-name.sh`, since 2026-12-24; backups in `/root/photon-changes/caller-name-*`; DEPLOY.md, "A caller's own name").
  Staging's ring group script is FusionPBX's of 2026-07-14, the live engine's is of 2026-04-08; the difference is the exit key alone. The proof is `engine/staging/prove_caller_name.py`: `before` on the originals of both,
  4 of 8 names (follow-me), 2 (ring group with an outside member) and 5 (page) set a variable on the leg that goes out; `after`, none, and 28 ordinary callers looked as before; `during`, calls stayed up.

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

### A1 on staging: what is installed (L1 and L2, 2026-12-12)

**CT 610 also serves production's demo.** Since 2026-12-10 production's PhotonVox publishes the `demo` organization to CT 610 (instance
`demo-sim`, over mgmtnet: DEMO.md P3-P5) and reads it for the demo's pane. Anything that restarts FreeSWITCH on CT 610 takes the production
demo down: a restart needs Connor's OK on the time (A1-PLAN §4), `uuid_kill <uuid>` is the only way to end one call (never `hupall`), and
`sofia profile … restart` is never used. The A1 pieces below were installed beside it without a FreeSWITCH restart.

| Piece | Where on CT 610 | Installed by (A1-PLAN) |
|---|---|---|
| The `apps` sofia profile | SIP **127.0.0.1:5190**, WS **127.0.0.1:5191** (nothing off the host; not 5090/5091: Connor's guard table drops 5060-5099 to 127.0.0.1, SPIKES §2f); Opus first, digest on every call and registration, candidate ACL `rfc1918.auto`; started with `sofia profile apps start` | `engine/staging/apps-profile.sh apply` (§12.1) |
| The event guard's loopback allow | Access control `photonvox-local`, default deny, one allow node 127.0.0.1/32, applied by no profile | the same transaction |
| Opus | `mod_opus` loaded and persisted (spike 2a's, kept) | `engine/staging/webrtc.sh apply` (§12.2) |
| coturn (Debian's 4.6.1, held) | 10.10.0.60:3478 (UDP, TCP), 5349 (TLS, a self-signed test certificate); relay ports 49152-49407; every peer denied but 10.10.0.60 | `engine/coturn/install.sh … --test-cert` (§12.3) |
| vox-gateway | Devices on **10.10.0.60:8443** (TLS, self-signed; its SPKI pin on the runner), admin API on **10.10.0.60:8782** (LXC 800's dev vox-api only); built 38494c2db258 at L1, rebuilt during L2 with the domain fix (`gateway-status` names the build running) | `gateway/install.sh … --test-cert` (§12.5) |
| vox-agent's gateway secret | `VOX_AGENT_GATEWAY_SECRET` with `VOX_AGENT_GATEWAY_OPERATIONS=live` (agent 0.4.0 since 04:39 UTC, above) | `agent/install.sh … --gateway` (§12.4) |
| Firewall lines (comments `photonvox-a1-*`) | 8782 from 10.10.0.80 only; 8443, 3478, 5349 and UDP 3478 from 10.10.0.80 and the runner (10.10.0.11); **the relay drop line** (UDP over `lo` to 10.10.0.60 from the relay ports, to any port outside FreeSWITCH's RTP range 16384-32768) ahead of `-i lo -j ACCEPT`; live and in `rules.v4` | `engine/staging/a1-firewall.sh apply` (§12.6) |
| Debugging tools | `strace`, `tcpdump` (`--no-install-recommends`), installed for L1 | by hand (SPIKES §2f) |

The dev stack on LXC 800 holds the A1 test organization (`a1.vox.test`: 201 Ada with a SIPp desk phone, 202 Bob app only, 203 Cy browser
only, 204 Dee desk only, 205 Eve app only at the annex; the ring group `front` and the page 250), seeded by `scripts/dev-stack.sh seed-a1`.

**Still there from spike 2a, to remove after L2** (A1-PLAN §14 "Then clean up"): internal's `wss-binding :7443` and its `apply-candidate-acl
rfc1918.auto`, extensions 9001-9010 in `spike.vox.test` (`webrtc.sh restore-spike` removes these and marks 7443 for the next restart window,
§12.2), and on LXC 800 the containers `vox-spike-a0-echo` and `vox-spike-a0-turn`.

**Waiting for the lead** (A1-PLAN P6c, §12.8 item 19): the P6c gateway first (`gateway/install.sh … --when-idle`, then `gateway-status`'s
`version`), then the `apps` profile again with `confirm-blind-transfer` (`apps-profile.sh check`, `undo`, `apply`, `verify`: the profile
alone stops and starts; app registrations come back, an app call up then ends; internal and the demo are untouched), then proofs 5, 6 and 13.
Also snmpd (A1-PLAN §16): CT 610's answers community `public` on every address, as FusionPBX's installer leaves it, and only iptables
keeps it in. Bind it to 127.0.0.1 as DEPLOY.md's step A1 does on CT 600: first check that nothing polls it, then a `.bak-a1-<date>` copy
of `/etc/snmp/snmpd.conf`, `agentaddress udp:127.0.0.1:161`, `systemctl restart snmpd`, and `ss -lnup` shows 161 on 127.0.0.1 only; with
`scripts/staging-check.sh` before and after.

**What a restart on CT 610 drops:**

| Restarted | Drops | Never touches |
|---|---|---|
| vox-gateway | app calls still up after its drain (up to 300 s) | desk phones, the demo, trunks |
| coturn | relayed app calls | everything else |
| the `apps` profile (`undo` + `apply`) | app registrations (they come back) and app calls | `internal`, the demo |
| vox-agent | presence for a few seconds; the demo's pane reads | calls |
| FreeSWITCH | **every call, the production demo's too** | only in a window Connor names |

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
  **FreeSWITCH copied from staging** (`scratch.sh fetch-switch`: staging's build, 1.11.5, `4bd5e80`; binaries, modules, libraries and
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
**Since 2026-12-12 it never writes 9 of the 32** (`defaults.EXCLUDED`, "HUEPC: the 911 route and the standard features" below): a new
domain gets 23 dial plans and 186 details, without eavesdrop, intercept and the other listen-in and unsure ones.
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

The first publish of a phone system adds its domain before it puts anything on the engine, the spoken greetings included (`publish.ensure_domain`, called by the service before the greetings and again by `publish`): vox-agent takes a sound only for a domain it manages, and `domain/add` is what makes it managed (2026-12-21: the first publish with a menu failed with HTTP 400 on `/v1/sound` when the greetings went first).

## Backup and restore (BUILD-GUIDE Step 2; 2026-12-12)

- `engine/live/backup_engine.sh <out dir> [<certificate>]`, on an engine as root: `pg_dump -Fc` of the FusionPBX database, a tar of
  FusionPBX's and FreeSWITCH's configuration, voicemail and faxes, recordings and greetings, the Lua scripts, and what runs beside
  FusionPBX (vox-agent, the firewall's saved rules, fail2ban's local settings, WireGuard, nginx's site and certificates, PhotonConsole's
  shim; since 2026-12-22 also vox-gateway, coturn and FreeSWITCH's unit), and a MANIFEST (versions, counts, sizes, sha256, seconds). With the
  suite's backup certificate (checked by its SHA-256) both parts are sealed as they stream, in pieces of 512 MB, because openssl cannot open a
  sealed file of 2 GB or more; the private key is never on the engine. The folder gets its name only when it is whole; a run that breaks
  off leaves a `.partial-…-FAILED` note.
- `engine/live/restore_engine.sh <backup> --target <hostname> [--key --cert] [--keep-gateways] [--start]`, on the target as root. **It erases the
  database of the machine it runs on**, so since 2026-12-22 (audit VOX-B-10) it wants that machine's own name, refuses while a call is up, refuses
  `--keep-gateways` for another engine's backup, and first saves what is there now to `/root/photon-changes/before-restore-<time>/`. At the end it
  says that all gateways are off and 911 does not work, and what turns them on. Then: checks the parts against
  the MANIFEST, stops FreeSWITCH, restores the whole database (the roles its grants and row-level policies name are made first, without a
  login), **switches every gateway off** unless `--keep-gateways` (a real recovery onto the engine's own address only), puts the files back,
  gives FusionPBX's login its restored password, empties the cache, puts SIP text messages and XML DTDs off where the backup is older than that
  (`docs/ENGINE-CHAT-OFF.md`), starts FreeSWITCH, and prints the counts against the MANIFEST.
- **The drill, run 2026-12-12** (`engine/scratch/restore-drill.sh`): from scratch engine `hue` (the HUEPC copy, the live roles and grants,
  two greetings and a voicemail file) to a fresh engine on an internal network. Backup 1.5 s (dump 0.24 s, files 0.06 s; 1.5 MB dump and
  0.4 MB of files, sealed), moved 0.8 s, a fresh engine 2.2 s, restore 8.2 s (database 1.9 s, files 0.4 s, FreeSWITCH 4.8 s); 31.5 s in
  all. Every row of every table the same as the source's but `v_gateways.enabled`, every backed-up file the same, every count as in the
  MANIFEST, 0 pg_restore errors, four SIP profiles running, no gateway, the menu answers, an extension reaches its voicemail, a call out
  fails INVALID_GATEWAY.
- **The drill with live-a's real data, 2026-12-12** (Connor's go for an unsealed one-off): live-a's database and files read at 04:15Z by
  the parts of `backup_engine.sh`, streamed to the runner (nothing written on CT 600), restored by `restore_engine.sh` into a throwaway
  scratch engine on LXC 800 (`vox-scratch-huepc`, internal network, no ports published, gateways switched off). Backup 4.4 s (versions
  and counts 1.7 s, `pg_dump -Fc` 1.5 s, the file tar 1.2 s); a 4.3 MB dump of a 34 MB database (119 tables, 14,659 rows) and a 4.2 MB
  file tar (745 entries: configuration, 4 recordings of 4.9 MB, no voicemail storage files). Restore 4.1 s (database 2.8 s, 0
  pg_restore errors; files 0.45 s). Every count as at the source: 2 domains, 10 extensions, 10 voicemail boxes, 14 voicemail messages, 1
  gateway, 107 dial plans, 1,533 call records, 4 recordings. 118 of 119 tables identical row for row; the one that differs is
  `v_gateways` (the gateway switched off, by design). Every file the same (546 files, 198 folders, 1 link; 0 differences). The copy then
  served the HUEPC proofs (ENGINE.md, "HUEPC: the 911 route and the standard features"). Removed the same day: the engine, its network,
  every copy of the backup (LXC 800 and the runner) and every file derived from it; the scratch image is kept. On the runner (ZFS) and
  LXC 800 (ext4 on LVM thin) a delete does not overwrite the old blocks, and NAS snapshots of the runner's home taken between 04:15Z and
  07:10Z on 2026-12-12 may still hold the dump: for Connor to check.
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
music, the extensions' caller ID names, hold music and 701's ring time, and the greetings' audio (in the engine backup only). Emergency-911
is not taken under management as planned: it carries 911 on a transfer (next section), and Connor decides first between retiring it and
leaving it watched as it is.

## HUEPC: the 911 route and the standard features (2026-12-12; code and proofs, nothing run on live-a)

Two changes Connor approved on 2026-12-12, built on branch `huepc/managed-911-features` and proved on the **restored copy of live-a**
(scratch engine `vox-scratch-huepc` on LXC 800, from that day's real backup, on an internal network with the HTC gateway switched off and
the `htc` profile not running; removed with the unsealed backup the same day, after the review's re-proofs). PhotonVox's own record of HUEPC (its adoption and published document) is in production's database, which
was not read: `engine/scratch/huepc_proof.py state` made it again from the engine with the code that made it in November (the takeover's
import, the protections' 5 retired dial plans, `protections: true`, HTC's gateway, ten-digit numbers, the validated 911 address, the
phone system's real id) and proved it exact: its build is the engine's 127 rows, nothing to write. Production steps: docs/DEPLOY.md, "HUEPC:
the 911 route managed, and the standard features".

### What actually carries 911 on HUEPC (found on the restored copy; corrected after the review of 2026-12-12)

**The hand-built `Emergency-911` (order 5) is skipped on a call's first hunt, and takes 911 and 9911 on any transfer within the domain.**
It tests `${user_exists}`, which FusionPBX's global `user_exists` dial plan sets at order 10 with an inline `set`: on a first hunt FreeSWITCH
sees it empty and the condition fails, so **a dialed 911 goes through PhotonVox's `photonvox.emergency`** (with the extension's emergency
caller ID, the site's 911 number), **933 too, and a dialed 9911 reaches no dial plan** (the phone gets 480). But the value stays on the
channel: when FreeSWITCH transfers the call within the domain's context, the re-hunt sees `false` (the last number was no user) and
Emergency-911 takes 911 and 9911, sends 911 to HTC with the extension's **outbound** caller ID, and `photonvox.emergency` is never reached.
Live, enabled global dial plans transfer that way after a hunt for a non-user number: `redial` (`*870`, order 60, which also stores every
call's number as the last dialed, 911 included), `call_privacy` (`*67<number>`, order 270), `is_transfer` (330), any blind transfer of such a
leg, and, once the standard features are added, `speed_dial` (`*0`, order 70, `session:transfer`). **Proved on the restored copy**
(`transfer-attempt`, loopback calls as 101, FreeSWITCH's dial plan log; the bridge fails inside FreeSWITCH with INVALID_GATEWAY, nothing
sent, no gateway loaded, internal network): 911 → `photonvox.emergency`; then `*870` → `redial` → transfer 911 → **Emergency-911** (its
`ALERT emergency call` log line, the bridge to HTC's gateway); `*67911` → `call_privacy` → **Emergency-911**; `*679911` → transfer 9911 →
**Emergency-911** (sent as 911); 9911 → nothing. Today HUEPC's outbound and emergency caller IDs hold the same ten digits (10-digit vs
E.164), so the dispatch location happens to match; with a second site or a per-user 911 number (the protections set
`emergency_caller_id_number` per extension; Emergency-911 sends `outbound_caller_id_number`) these calls would present the wrong number and
location.

How the code sees it now: `compare.outbound` reports both hunts (`…; on a transfer within the domain: Emergency-911 (order 5): …`) and
includes the engine's global dial plans; `fusionpbx.emergency_read` fails a publish whose kept hand-built dial plan takes 911, 933 or 9911
(with 9 or a site's prefix) before the emergency route (`kept_before_emergency`); `import-routes` refuses to keep such a dial plan.

**Connor's decision, before anything else on HUEPC's 911 (DEPLOY.md E1-E3):**
- **Retire it** (recommended): `protect-apply <HUEPC> Emergency-911` beside the five retired in November (retiring is additive since this
  fix; before, it replaced the list and the next publish would have deleted those five), then a publish switches it off (1 row updated,
  nothing else). Proved on the copy: the publish updated exactly that row, the post-publish check 7 of 7, drift 0, and then 911, `*870`
  after 911 and `*67911` all took `photonvox.emergency` (emergency caller ID); 9911 and `*679911` reach nothing. Undo: `protect-unretire`
  (watched again; no publish touches it) and Connor's one-line command switching it back on (proved: drift 0 after).
- **Leave it watched as it is** (no change): transfers to 911 keep using it with the outbound caller ID. Then the standard features' `*0`
  speed dial (H6) is one more way into it.
- 9911 (separate; decided and built on branch `hickory/prefix-911`, "HUEPC: 911 with a 9" below): the site's `outside_prefix: "9"`. The
  compiler writes it as an **optional** 9 on every outbound route (it does not require one anywhere), so the emergency route takes 9911 and
  9933 and nothing dialed without the 9 routes differently.

How the two routes differ (the generated one runs on a first hunt; the hand-built one on a transfer):

| | Emergency-911 (hand-built, kept) | photonvox.emergency (PhotonVox, managed since the protections) |
|---|---|---|
| Order | 5: before FusionPBX's `user_exists` (10): skipped on a first hunt, takes 911/9911 on a transfer | 100: after the global dial plans that set the call's variables |
| Numbers | `^9?911$` (911 and 9911) | `^(911|933)$` (no outside-line prefix: HUEPC's site has none in the document; with `outside_prefix` 9: `^(?:9)?(911|933)$`) |
| Number sent to HTC | always `911` | the number dialed (`911` or `933`) |
| Caller ID | the extension's outbound caller ID | the extension's emergency caller ID (each extension's, set by the protections: the site's 911 number) |
| Extra | a log line `ALERT emergency call ...` | `continue_on_fail` on carrier errors; a synthetic call (the post-publish check) is logged and hung up instead of bridged |
| Rows | `continue=""`, its 12 details' `enabled` empty | `continue="false"`, 16 details enabled |

### Change 1: hand-built dial plans managed exactly as they are (not Emergency-911)

- **The construct** (`fusionpbx.Adoption.kept`; `manage import-routes`, `import-routes-apply`, `import-routes-undo`): a hand-built dial
  plan and its details, every column as read from the engine when it is taken under management, kept in the phone system's adoption (beside
  the retired dial plans), not in a version's document: **every version's build emits them**, so a republish of an older version (an undo)
  never drops them from the manifest, and so never deletes them. A publish writes them back when they were changed or removed (the writer
  compares them column by column, as every row it writes); the drift check compares them as PhotonVox's own (`changed`, `missing`), and they
  are no longer watched by hash. Refused for anything but a watched hand-built dial plan of the domain, and (since the review of
  2026-12-12) for one whose details carry no domain, one in a context other than the domain's own or `public` (it would run in other
  domains' calls), one changed since the takeover (its hash or a detail's differs from what the drift check watches: look at the drift
  first), one that carries a PIN or a password (kept rows are stored in PhotonVox's database as they are; **kept rows never hold a secret**),
  and one that takes 911, 933 or 9911 ahead of the emergency route (above). `import-routes-undo` makes them watched again and drops their
  records of what was published, so no later publish removes them. `readopt` keeps them kept. The operator's commands that change the
  adoption (`import-routes*`, `protect-apply`, `protect-unretire`, `readopt`, `watch-outside`) and every publish take the phone system's
  row lock (`service.lock`), so an undo never interleaves with a publish that read the adoption before it.
- **Which rows:** none on HUEPC for now: Emergency-911 was the reason, and it is refused (above). The construct stays for a hand-built route
  that takes no emergency number.
- **Proved on the copy (before the review; Emergency-911 as the example)** (photonvox_rw, the real writer through `publish.publish`, vox-agent 0.4.0 clearing the cache): the dry run 1 dial
  plan and 12 details, 0 rows the publish would write, calls out unchanged; the publish with them kept wrote nothing (140 rows unchanged; a
  snapshot of all 119 tables identical, `update_date` included; only the dial plan cache file cleared); drift 0. **Deleted by hand:**
  drift `missing` 13, the publish inserted 13, drift 0, every column as before but FusionPBX's `insert_date`. **Edited by hand** (switched
  off, order 150, the bridge number and the destination detail changed): drift `changed` 2, the publish updated 2, drift 0, every column but
  `insert_date`/`update_date` as before. The same put-back under the scoped write role (`gate-rw-scope.sql` applied to the copy for the
  test, then undone). The post-publish check through the agent: 4 numbers reach their menu or extension, premium refused, 911 and 933 read;
  all ok.

### Change 2: FusionPBX's standard features, without listen-in

- **What HUEPC gets** (`app/engine/features.py`, `manage standard-features | add-standard-features | remove-standard-features`): the 22
  standard dial plans it lacks (178 details), from the reviewed 5.5.12 contract, for HUEPC only, never through `upgrade.php --defaults`. On:
  domain-variables, speed dial `*0`, default caller ID, user and default hold music, page-extension `*8<ext>` (one-way, behind a PIN),
  number queue `*800<ext>`, wake-up `*925`, valet park `*5900` and `*5901`-`*5999`, call screen (for an extension that has it on),
  ring-group forward `*75`. Off, as FusionPBX adds them: call limit, call block, default language, caller ID lookup, page `*724`, DISA
  `*3472`, valet park in/out, operator `0`, extension queue. `recordings` (`*732`) was already there and stays as it is.
- **Never added** (`defaults.EXCLUDED`, the same list for new domains): listen-in: eavesdrop `*33<ext>`, intercept-ext `**<ext>`,
  group-intercept `*8`. Not sure, so out until Connor decides: user_record and record_all (call recording: others could hear the calls later),
  nway_conference (a conference anyone who dials its name joins), conf-xfer (a page's conference transfer), bind_digit_action (`*3` mid-call
  makes conference `*30<ext>`, which anyone can join with the engine's global `*30`), provision (`*11`/`*12`: a phone logs in to another
  extension). A test reviews all 32 by name and fails on any dial plan that runs eavesdrop, intercept, a conference, a recording or a digit
  binding and is not excluded.
- **The guard**, as add-domain's: vox-agent must allow `backup` and `cache/delete`; the domain must be there by id and name; conflicts
  refuse before anything is written; a backup; one repeatable-read transaction that fingerprints every other domain **and HUEPC's own rows**
  before and after, and reads the new rows back against the contract; the cache; the fingerprints once more; undone on any failure.
- **Conflicts on HUEPC: none** (read again on the copy after the review's changes, which add the engine's global dial plans, a transfer's
  re-hunt and a second reading inside the write's transaction). No added dial plan answers an extension (100-108, 701), an alias, the menu
  (900), a ring group (none), a dial plan's number (`*732`, 900), takes a code of a global dial plan ordered after it, or changes which dial
  plan takes 911, 933, 9911, 988 or any other of the 24 test numbers from any extension.
  Five continuing dial plans run before PhotonVox's routes (domain-variables at 20, speed_dial at 70, default_caller_id and user_hold_music at
  80, default_hold_music at 82) and change nothing there on this engine: they only set variables, the hold music ones only when
  `hold_music` is empty (the engine's global `hold_music` is set), default_caller_id only from `default_*_caller_id_*` variables, which are
  not set on this engine; the emergency calls' caller ID was the same before and after (+1…4424 for 101). Notes, FusionPBX's as in any
  domain: number queue `*800<ext>` is never reached (page-extension, order 250, takes `*8` followed by 2 to 7 digits first); wake-up's
  dial plan says `time_zone_offset=-7`; page, page-extension, DISA and ring-group forward ask for a random 8-digit PIN nobody has been told
  (it is in their rows).
- **Proved on the copy:** the dry run (22, 178, 0 conflicts); added in 5 s (the backup 0.65 s, 4.3 MB): a snapshot of all 119 tables shows
  exactly 22 dial plans and 178 details added in HUEPC and nothing else changed anywhere; read as photonvox_ro, the new rows are the
  contract minus the excluded and `recordings`, and no excluded app is in the domain; drift 0; run again "already added" with nothing
  changed; removed: every row of every table as before (only the dial plan cache file differs); removed again "not there"; added again for
  calls. With SIPp phones and FreeSWITCH's dial plan log: 101 and 102 register and call each other; an unregistered extension's call goes to
  voicemail and a message is stored (row and file under `/voicemail`; recorded with a loopback call, because the copy's SDP names
  production's public address, so a SIPp phone's audio cannot reach it); `*97` reaches voicemail; `*925` wake-up, `*8102` page-extension and
  `*75` ring-group forward answer and run their scripts; park: 101's call parked on `*5900` took lot `*5901` and 102 picked it up with
  `*5901`; `*33102`, `**102` and `*8` reach no dial plan (480); 911 and 933 still go to `photonvox.emergency` (INVALID_GATEWAY, nothing
  sent) and 9911 nowhere, as before. The same add and remove under the scoped write role.
- **Drift watches them (since the review of 2026-12-12):** the standard dial plans under PhotonVox's ids (these 22, and add-domain's) are in
  no build, so nothing compared them; seven run before `photonvox.emergency` (domain-variables 20, call-limit 25 off, call_block 40 off,
  speed_dial 70, default_caller_id 80, user_hold_music 80, default_hold_music 82), and call-limit switched on by hand would make a 911 call
  busy (`limit … !USER_BUSY` with HUEPC's `limit_max` 5). The drift check now compares each with the reviewed contract
  (`standard_changed`: the columns or `details` that differ; not the PINs, not `dialplan_enabled` of a feature the document manages): a
  difference marks the phone system changed. A publish does not put them back (they are not in its build): the report says which, and
  `remove-standard-features` then `add-standard-features` restores them. Proved on the copy: call-limit switched on and a default_caller_id
  detail edited by hand → `standard_changed` 2 (call-limit order 25 `dialplan_enabled`, default_caller_id `details`); removed and added back
  → 0. Drift also lists every EXCLUDED dial plan found in a domain as `extra` (all nine; before, only the three listen-in ones).
- **Undo, and what is never undone:** `remove-standard-features` removes only rows under PhotonVox's ids and refuses a domain PhotonVox's
  add-domain made (its standard rows are add-domain's: `remove-domain` takes them). An undo after a failed step deletes the new rows first
  (committed); a cache that then cannot be cleared is reported as `undone` with the entry to clear, never as "stuck": only a delete that
  fails is stuck (the same for add-domain's undo when the agent does not answer).
- **New domains (a change of behavior, for Connor):** `manage add-domain` (and a first publish) now write the 23, not the 32. Before, a new
  domain got eavesdrop and the two intercepts switched **on** until its first publish switched them off. Consequences: the document's
  `features.eavesdrop` / `features.intercept` (owners only) have nothing to switch on a new domain; FusionPBX's per-extension call
  recording (user_record) does not work there. Domains added before keep their rows; `remove-domain` still removes all 32.
- **Listen-in through the engine's global dial plans (the review of 2026-12-12; Connor's command in DEPLOY.md, G1):** live-a's **global**
  dial plans (every domain's: FusionPBX's handler loads context `global` for every domain) include `intercept-ext-polycom` (`*97<ext>`,
  order 290, enabled, no PIN) and `nb-conference` (`*30<digits>`, order 345, enabled). So "the standard features without listen-in" was not
  true for HUEPC, nor for any domain add-domain makes. Proved on the restored copy (loopback calls as 101): `*97102` → intercept-ext-polycom,
  `answer` then `lua intercept.lua 102` (takes 102's ringing call); `*3012` → nb-conference, `conference(12@huepc…@default)`.
  **`intercept.lua` also takes any call by its uuid:** its `proxy_intercept()` runs before any PIN check and runs `intercept` on the uuid an
  INVITE's `X-intercept_uuid` header names (FreeSWITCH maps an INVITE's X- headers to `sip_h_X-*`), with no call-state or domain filter:
  a SIP client that knows a call's uuid can take an answered call, or another domain's, by dialing `*97<anything>` with that header (read
  from the source on the copy, `/usr/share/freeswitch/scripts/intercept.lua`; not exercised). Connor's command switches both off; on the
  copy, after it: `*97102` and `*3012` reach no dial plan, `*97` still reaches voicemail, and drift's `engine_listen_in` is empty.
  The drift check lists every enabled global dial plan that matches `defaults.REACH_IN` (`engine_listen_in`, not a change of state), and
  `watch-outside` (its baseline taken after the command) reports them changed if a FusionPBX upgrade switches them back on. The install
  domain (`pbx-pa.photoninfra.xyz`, context `10.10.0.21`) has eavesdrop and both intercepts on, but no extension: nothing can dial them.

## HUEPC: 911 with a 9, and Emergency-911 retired (2026-12-12; code and proofs, nothing run on live-a)

Connor approved both on 2026-12-12 ("1. Please go ahead" for 9-911, "2. Please do" for retiring Emergency-911) and said about the 9, directly:
"I don't want users to have to dial 9 before dialing out. If they dial a valid number, it should go out." Built on branch `hickory/prefix-911`
from `main` at a921d18; proved on a scratch engine (`vox-scratch-p911`, LXC 800, a closed network, `engine/scratch/prefix911.py`), with
FreeSWITCH's own dial plan log and SIPp phones registered inside it. CT 600, production's PhotonVox, staging (CT 610), DNS and GDMS were not read
or changed. Production steps: docs/DEPLOY.md, step 13 and blocks E1-E3.

### What the compiler does with an outside-line prefix (read, then proved)

- **The 9 is optional on every outbound route, never required.** `compiler/compile._prefixed` writes `^(?:9)?…` in front of the emergency
  route, every category of the block route and its exception gate, the service route (988, 711, 311), national, toll-free and each
  international route. A number dialed without it matches the same pattern with the same capture, so the same route sends the same digits.
  The earlier warning ("`outside_prefix: "9"` also prefixes the other routes") was right in that sense only: they accept a 9, none needs one.
- **No number can be read two ways.** With the 9 optional, a string starting with 9 that already routed without it (a ten-digit number in area
  code 901, 912, 919…) still routes as it did; a string that did not route and is 9 plus something that does, now goes where the something goes,
  sending the something. Proved over 9,208 dialed strings, for 8 and for 9 (`tests/unit/test_prefix911.py`): not one string that does
  not start with the prefix routes differently, and every string that starts with it and routed before routes the same.
- **An extension can never start with 9** (the document's extension shape is `[1-8]` then 1 to 4 digits), so a 9 never hides one; for the prefix 8
  the document is refused when an extension starts with it (`extension_prefix`), which `protect-apply` now checks before it changes the draft.
- So **the design is the site's `outside_prefix: "9"`** (a field that has been in the document since the start), not a new emergency-only list:
  there is nothing to make optional, and nothing else in the compiler changes. The only compiler-visible effect on HUEPC is six route patterns
  (below). An emergency-only list (a new field) was considered and not built: it would fix 9911 and 9933 and leave 9 + number at 480, which
  Connor's words ("people used to dialing 9 should still get through") say they want fixed too.

### 911 at every site: behind an 8 or a 9, and never hidden (December audit VOX-B-5 and VOX-B-6, 2026-12-22; not deployed, not proved on an engine)

Two things above are no longer true of what the compiler writes:
- **9911, 9933, 8911 and 8933 reach the emergency route at every site**, whether or not it has an outside-line prefix: the pattern is always
  `^(?:8|9)?(911|933)$`. Before, a site without the prefix gave 9911 no route at all, and so did 8911 at a site that dials 9. Nothing else is
  lost: 8911 and 9911 can never be extensions (`validate.RESERVED`). The site's prefix still decides about every other number.
- **An emergency call never hides its number, on any carrier.** `*67911` goes through FusionPBX's `call_privacy` and re-enters the emergency
  route with the caller ID marked private. The route now cancels that right before the bridge (`unset sip_h_Privacy`, `unset
  origination_privacy`, `set privacy=no`, `privacy no`), as the Telnyx route has since 2026-12-21 (docs/TELNYX.md). `*67` works as before for
  every other number.

Both reads of 911 follow: `emergency, read` and `emergency, live read` now want all six forms (911, 933, 8911, 8933, 9911, 9933) on the
emergency route of every phone system, and the first also fails a route that would let the number be hidden. A kept hand-built dial plan that
takes 8911 ahead of the emergency route is refused like one that takes 9911.

**What the next publish writes:** the `photonvox.emergency` dial plan and its details, nothing else. For a protected Hickory-shaped domain: one
changed pattern, four added actions, and the details after them renumbered. For an adopted domain without the protections: no row (PhotonVox
writes no outbound route there). Until a system is published again, its drift check lists those rows under `waiting`: the engine still holds exactly
what the last publish wrote (the manifest's fingerprints), and this PhotonVox writes it differently. That is no hand edit, so the phone system stays
"ready" (docs/DEPLOY.md, "The December audit's release").

### The second way out for 911 (2026-12-23, branch `feature/911-backup`; not deployed, not on staging)

The whole of it, with the staging plan: docs/911-SECOND-WAY-OUT.md, part 2. What is on an engine:
- **One more dial plan per number**, only where a site or line has a second way: `photonvox.emergency-<digits of its 911 number>`, order 99, on the same pattern,
  and only for a phone whose `emergency_caller_id_number` is that number. `photonvox.emergency` (100) keeps every character. Nobody with a second way: the same rows as before.
- **Two bridges in one route.** Before the first: `continue_on_fail=true` (whatever ends the attempt moves the call on), `leg_progress_timeout` (for the carrier's leg only: exported
  `nolocal:`), `outbound_redirect_fatal=true` (a 302 is no answer: FreeSWITCH would call the address in it, again and again if it is the carrier's own), and the hook `api_on_media`, which runs
  `uuid_setvar ${uuid} continue_on_fail <AFTER_SOUND>`: once the first leg has sound, only a network's failure moves the call on. The last three are exported to the leg alone and taken back before the
  second bridge, which has a minute of silence of its own. `call_timeout=300`: without it FreeSWITCH gives up on a leg that rings after 60 seconds, and a ringing 911 center with it.
  Between the two: the second carrier's number, its `sip_cid_type`, and no privacy again.
- **Why `true` and not a list:** a carrier's own reason counts more than its status in FreeSWITCH. `503` with `Reason: Q.850;cause=47` (no resource, what a gateway to the telephone network says when its lines are
  full) has no name there; with 16, 19, 21, 57 or 96 it is "hung up", "no answer", "refused"... Tried on 1.11.1: with a list of causes, each of these ended a 911 call with nobody, while a second carrier stood ready.
- **`sip_cid_type` in the route does nothing on a call through a gateway** (`cid_locked` in mod_sofia.c): the header a carrier gets is the gateway's own setting (FusionPBX's "Sip CID Type" on its row: `pid` for Telnyx since
  `telnyx-gateway.sh`), beside the number in `From` (`caller_id_in_from`). Both must be right on the row of a second carrier.
- **Read in the source of FreeSWITCH 1.11.1 and 1.11.5:** 180, 182 and 183 end the `leg_progress_timeout` clock; 100 and 181 don't. The clock counts whole seconds, so 6 is 6 to 7.
  1.11 gave some causes new numbers (PROGRESS_TIMEOUT 607 became 807, ALLOTTED_TIMEOUT 602 became 802, GATEWAY_DOWN is 809): that is why `AFTER_SOUND` has names.
- **Found, not changed:** `CONTINUE_ON_FAIL` of the ordinary outbound routes still has the numbers of 1.10 (602, 607). An ordinary call has one gateway today, so nothing depends on it; before it gets a second one the
  list needs the new numbers, and 102 and 808.
- **Call records:** `last_app` is `bridge` and `last_arg` names the gateway the call went to last: that is how the monitor and the Dashboard know the way, each call by the version it began under (`ways911.history`:
  the order may have been turned around since). The adapter's
  read login needs both columns (`engine/staging/dashboard-grants.sql`; on the live engine the read role has them since gate 1c).
- **The engine's own refusal of commands** (`engine/live/gate-rw-commands.sql`) lets the hook through (`engine/tests/test_rw_commands.py` writes this phone system's rows too).

### The change set: one dry run, one apply, one publish, one undo

1. **The document** (`takeover.with_outside_prefix`): the site's `outside_prefix` set to 9. `manage protect` (dry run) and `manage protect-apply`
   take `--outside-prefix <8|9|none>` (and `--site <key>` when the document has more than one site) beside the dial plans to retire:
   `protect $HUEPC 101 --outside-prefix 9 Emergency-911`. `none` clears it.
2. **Emergency-911 retired** with the machinery of November and of the earlier fix: `protect-apply … Emergency-911` retires it beside the five
   already retired (additive); naming a dial plan already retired again changes nothing (before, the second `protect-apply` of a pair refused:
   "not a hand-built dial plan"; the retired row is kept as it was when retired, switched on, so `protect-unretire` still gives it back).
3. **The dry run names everything** (`protect`): `would_write`, one line per row the publish would write (table, new or changed, the dial plan by
   name, the columns, and a pattern's value now and as built); `forms`, every form people dial (`compare.FORMS`, 55 of them) before and after, the
   changed ones with both readings and the unchanged ones with where each goes; `emergency`, 911 and 933 read twice (below) on the state after.
   Nothing is written, here or on the engine; run twice, the same.
4. **The post-publish read grows** (`fusionpbx.emergency_read`, and a new one on the engine's own rows):
   - `emergency, read` (the plan, as before): every form the site dials, now 911, 933, 9911, 9933 with the prefix 9; and the habit forms the
     site does not declare (8 or 9 alone) must reach no route but the emergency route (`taken_by`: a result only when a route of the plan takes
     one, e.g. a national pattern that matched 8911, or a block category).
   - `emergency, live read` (new, `compare.emergency_live`, rows from `app/engine/live911.py`; for an adopted, protected domain): the engine's own
     dial plans, the domain's and the global ones, evaluated for every enabled extension, on a call's first hunt and on a transfer within the
     domain: each declared form must be taken by `photonvox.emergency` and nothing before it, and bridge to the emergency gateway sending exactly
     911 or 933; an undeclared habit form must reach no other dial plan. This is what sees a hand-built dial plan ahead of the route
     (Emergency-911, order 5), which the plan cannot show. **It is made twice** (review of 2026-12-12). **Before the write**, on the rows the
     write would leave on the engine (the engine's rows now, the build's over them, the rows the previous publish wrote and this build drops
     gone): a failure refuses the publish with nothing written, no cache cleared and PhotonVox's record of the engine unchanged; the version is
     `failed` and its error ends "refused before anything was written to the engine". **After the write**, on the engine as it is: a failure
     there (it should not happen once the first passed) fails the publish and the version before is put back, like any failed check. Both
     reads err toward finding a dial plan that takes the call, as `fusionpbx.answers()` does, for a dial plan that is **about the number**
     (one of its `destination_number` conditions holds for it and not for ordinary ten-digit numbers): a condition on a field the read cannot
     value (a SIP header, a variable an earlier dial plan or the leg set, `${call_direction}` in a dial plan ordered after the one that sets
     it) counts as holding, such a dial plan that continues is read like any other (it takes the call when it has a bridge, transfer, hangup
     or respond), and the failure names the dial plan and the field it assumed. A dial plan about no number in particular is read as before:
     found on the copy of live-a, reading FusionPBX's standard `call-forward-all` (no number named; it gates on `${forward_all_enabled}`,
     which a number that is no user leaves empty) as holding refused every publish, 8911 included. A domain with no enabled extension fails every declared form: no caller was
     read, which is not a pass. The dry run's own `outbound` reading is unchanged (it says what it can value).
5. **Undo** (DEPLOY.md, E3): `protect-unretire Emergency-911`, then `republish` of the version before (its document has no prefix, so every
   pattern goes back), then Connor's one command switching Emergency-911 on. Proved byte for byte below.

What the change writes on HUEPC's engine, exactly (the dry run's `would_write`, equal to the rows that changed in a snapshot of all 119 tables):
**10 rows, none new**: `v_dialplans` Emergency-911 (`dialplan_enabled` off) and the XML of `photonvox.block`, `.emergency`, `.national`,
`.service`, `.toll_free`; and `v_dialplan_details` the destination pattern of those four (the block route has none). HUEPC's document allows no
international country, so there is no international route to change; with one allowed, the dry run lists two rows more.

### Where each form goes, before and after (FreeSWITCH's dial plan log, a SIPp phone as extension 101)

Placed from SIPp on the closed network, gateways off and unloaded: the bridge fails inside FreeSWITCH (`INVALID_GATEWAY`, SIP 484; nothing is
sent), a dial plan that refuses hangs up `CALL_REJECTED` (603), a call no dial plan takes is answered 480. "sends N" is the number FreeSWITCH ran
the bridge with. Before: the copy as live-a is (protections version, Emergency-911 on). After: the change set published.

| dialed | what | before | after |
|---|---|---|---|
| `911` | 911 | photonvox.emergency (sends 911), 484 | same |
| `933` | 933 address read-back | photonvox.emergency (sends 933), 484 | same |
| `9911` | 9 + 911 | no route, 480 | **photonvox.emergency (sends 911), 484** |
| `9933` | 9 + 933 | no route, 480 | **photonvox.emergency (sends 933), 484** |
| `8911` | 8 + 911 | no route, 480 | same |
| `8933` | 8 + 933 | no route, 480 | same |
| `99911` | 9 9 + 911 (not a form) | no route, 480 | same |
| `91911` | 9 1 + 911 (not a form) | no route, 480 | same |
| `2125550123` | ten digits | photonvox.national (sends 2125550123), 484 | same |
| `12125550123` | 1 + ten digits | photonvox.national (sends 2125550123), 484 | same |
| `+12125550123` | +1 + ten digits | photonvox.national (sends 2125550123), 484 | same |
| `5550123` | seven digits | no route, 480 | same |
| `92125550123` | 9 + ten digits | no route, 480 | **photonvox.national (sends 2125550123), 484** |
| `912125550123` | 9 + 1 + ten digits | no route, 480 | **photonvox.national (sends 2125550123), 484** |
| `95550123` | 9 + seven digits | no route, 480 | same |
| `82125550123` | 8 + ten digits | no route, 480 | same |
| `8005550100` | toll-free | photonvox.toll_free (sends 8005550100), 484 | same |
| `18005550100` | 1 + toll-free | photonvox.toll_free (sends 8005550100), 484 | same |
| `98005550100` | 9 + toll-free | no route, 480 | **photonvox.toll_free (sends 8005550100), 484** |
| `9005550100` | premium 900 | photonvox.block (hangup CALL_REJECTED), 603 | same |
| `99005550100` | 9 + premium 900 | no route, 480 | **photonvox.block (hangup CALL_REJECTED), 603** |
| `7249765100` | premium NXX-976 | photonvox.block (hangup CALL_REJECTED), 603 | same |
| `97249765100` | 9 + premium NXX-976 | no route, 480 | **photonvox.block (hangup CALL_REJECTED), 603** |
| `8765550100` | Caribbean (Jamaica) | photonvox.block (hangup CALL_REJECTED), 603 | same |
| `98765550100` | 9 + Caribbean | no route, 480 | **photonvox.block (hangup CALL_REJECTED), 603** |
| `3405550100` | USVI (national) | photonvox.national (sends 3405550100), 484 | same |
| `7875550100` | Puerto Rico (national) | photonvox.national (sends 7875550100), 484 | same |
| `988` | 988 | photonvox.service (sends 988), 484 | same |
| `9988` | 9 + 988 | no route, 480 | **photonvox.service (sends 988), 484** |
| `711` | 711 | photonvox.service (sends 711), 484 | same |
| `9711` | 9 + 711 | no route, 480 | **photonvox.service (sends 711), 484** |
| `311` | 311 | photonvox.service (sends 311), 484 | same |
| `9311` | 9 + 311 | no route, 480 | **photonvox.service (sends 311), 484** |
| `411` | 411 | no route, 480 | same |
| `9411` | 9 + 411 | no route, 480 | same |
| `211` | 211 | no route, 480 | same |
| `511` | 511 | no route, 480 | same |
| `611` | 611 | no route, 480 | same |
| `811` | 811 | no route, 480 | same |
| `011442079460000` | international (UK) | photonvox.block (hangup CALL_REJECTED), 603 | same |
| `9011442079460000` | 9 + international | no route, 480 | **photonvox.block (hangup CALL_REJECTED), 603** |
| `+442079460000` | + international | photonvox.block (hangup CALL_REJECTED), 603 | same |
| `100` | extension 100 | local_extension (bridges to the phone) | same |
| `102` | extension 102 | local_extension (bridges to the phone) | same |
| `701` | extension 701 (elevator) | local_extension (bridges to the phone), 480 | same |
| `900` | the main menu | HUEPC Main Menu (ring_ready ) | same |
| `9100` | 9 + extension 100 | no route, 480 | same |
| `9900` | 9 + the main menu | no route, 480 | same |
| `*97` | voicemail | vmain_user (answer ) | same |
| `*732` | recordings | recordings (answer ) | same |
| `*9195` | echo test | delay_echo (answer ) | same |
| `*9411` | recent calls | emergency_recent_calls (lua pin_number.lua) | same |
| `*67911` | hide caller ID, 911 | call_privacy (privacy full) → Emergency-911 (sends 911), 484 | **call_privacy (privacy full) → photonvox.emergency (sends 911), 484** |
| `*679911` | hide caller ID, 9 + 911 | call_privacy (privacy full) → Emergency-911 (sends 911), 484 | **call_privacy (privacy full) → photonvox.emergency (sends 911), 484** |
| `*870 after 2125550123` | redial after 2125550123 | redial (transfers to 2125550123) → photonvox.national (sends 2125550123), 484 | same |
| `*870 after 911` | redial after 911 | redial (transfers to 911) → Emergency-911 (sends 911), 484 | **redial (transfers to 911) → photonvox.emergency (sends 911), 484** |
| `*870 after 9911` | redial after 9911 | redial (transfers to 9911) → Emergency-911 (sends 911), 484 | **redial (transfers to 9911) → photonvox.emergency (sends 911), 484** |

**Reading it:** every form dialed without a 9 is the same before and after (911, 933, 988, 711, 311, ten digits, 1 + ten digits, +1, toll-free,
premium, Caribbean, international, extensions, the menu, the feature codes). What changed: the 9 + forms go where the rest of the number goes
(9911 and 9933 to the emergency route among them); and 911 re-entered by a transfer (`*870`, `*67911`, `*679911`) now takes
`photonvox.emergency` instead of Emergency-911. A 9 before something that never routed (411, an extension, the menu, seven digits, 99911,
91911) is still not routed, and neither is an 8 before anything (the site does not use 8).

### Proofs, on the copy

All of it from one run of `engine/scratch/prefix911.py run` with the real operator commands (`app.manage`) in the order of the runbook, in the
test `api/tests/api/test_scratch_prefix911.py`. **Run again on 2026-12-12 (night) after the review's fixes**, on the same dump; what it kept is in
`~/vox-p911/results/` on the runner (mode 700, no secrets): `results.json` (with `facts`: the numbers below, read from the test's own dumps),
the dumps themselves (`change-dry-run`, `change-publish`, `change-drift`, `refused-publish`, `failed-e3-publish`, `undo-drift` and the rest, `.json`),
and `before-after-table.md`. The script's assessment printed 15 of 15 held; the test asserts, besides, what DEPLOY.md quotes (13 checks and their
kinds, which checks failed in the refusal and the exact error, the drift's five lists on both sides of the undo), so a run that shows something
else fails. (An earlier run, before the review, whose per-step files were not kept, gave the same table and 11 of 11 on an earlier set of checks.)

- **The state before is live-a's.** Restored from the pg_dump of 2026-11-13 23:59 (see "What the copy is" below); the takeover, the ten-digit
  numbers to HTC, the validated 911 address and the five retired dial plans replayed with today's code; the baseline above is that state.
  A snapshot holds 119 tables.
- **Dry run:** twice, the same output; a snapshot of every table (119) taken before and after is identical: nothing written. It named 10 rows,
  0 of them new; its `forms`: 55, 13 changed and 42 unchanged; its 8 emergency results (911, 933, 9911, 9933, read twice) all ok.
- **Apply twice, publish twice:** the second `protect-apply` is the same draft; the first publish `ready` with 13 checks, all ok (4 inbound and 1
  route, `emergency, read` 911 933 9911 9933, `emergency, live read` the same four); the second publish wrote nothing (snapshot identical).
  Drift: `changed`, `missing`, `extra`, `hand_built_changed`, `standard_changed` all `[]`.
- **The publish wrote what the dry run named:** the rows that differ between the snapshots, dates and users excepted, are the 10 rows of
  `would_write`, with the same columns (checked by the script, `dry_run_vs_publish`).
- **The forms:** 57 placed (the 55 and the three redials, less the one that needs a call before it); 16 differ between before and after, 41 are the
  same. Of the 18 forms with a leading 9: 12 changed, and each goes where the number without the 9 goes after the change (the same dial plan,
  the same action, the same answer; the script checks it, review finding); the six that did not change are exactly 9100, 9900, 9411, 95550123,
  99911 and 91911 (the script checks that list, so one of them starting to route fails the run).
- **Undo:** `protect-unretire`, `republish` of the version before, then the one command (it returned `Emergency-911`): every table identical to
  the snapshot before the change, dates excepted, **0 rows differ**; drift all `[]`; all 57 forms as before, 9911 and 9933 at 480 again.
- **The refusal:** the prefix without the retirement: the dry run's `emergency` shows 911 and 9911 failing ("extension 100, on a transfer:
  Emergency-911 (order 5): bridge gateway/…/911") while the plan's own read passes; the publish is `failed` with the error "2 of 4 checks failed;
  the first: emergency, live read 911; refused before anything was written to the engine" (the four are the live read's results, made on the rows the
  write would leave: the failing ones are 911 and 9911); nothing differs from the snapshot before, every form as before. Before the review this
  read ran after the write, the error read "2 of 13 checks failed", and the version before was written back.
- **A failure after the write, with Emergency-911 retired** (what a failed E3 leaves; new): `protect-apply` as E2, the publish writes, vox-agent
  cannot clear the cache once, the version is `failed` ("publish failed: the engine did not take the change (Photon has been told); version N
  restored"; N is the version before), and the restore writes N from the adoption as it now is. Result: **one row differs from before the attempt,
  Emergency-911's `dialplan_enabled` (off)**; the routes are N's (no 9). Forms: only the four that re-enter the dial plans differ from before: `*67911`
  and `*870 after 911` now take `photonvox.emergency` (Emergency-911 is off); `*679911` and `*870 after 9911` reach no dial plan (480: Emergency-911
  took 9911 on a transfer, and is off, and the routes without the 9 do not). A plain `publish` again then gives E3 whole. This is why DEPLOY.md no
  longer says "nothing needs undoing".
- **The change set again after the undo:** the same result; 0 rows differ from the first time, every form the same.
- **Found by the run:** the first re-run refused the real copy's publish at "emergency, live read 8911": the read, made to err toward taking the
  call, read FusionPBX's standard `call-forward-all` (order 515, which names no number) as carrying every call. Only a dial plan about the number is
  now read that way (`compare._names`); the unit tests keep both cases.

**To run it again** (from the runner, in a checkout; a pg_dump of the domain's engine, the HTC gateway's id, the five dial plans November retired
by name; on the 2026-11-13 dump they are `call_direction-outbound.10-11-NANP`, `Block-premium-and-Caribbean`, `HTC-7248257313`,
`HTC-400-to-7245876171`, `HTC.10-11-NANP`):
`engine/scratch/prefix911.py up <dump> <gateway id> "<name>|<name>…"` (a minute: the closed network, the engine, the dump restored with every
gateway off and every SIP password replaced, PhotonVox's two roles, the test database), `engine/scratch/prefix911.py run <results folder>`
(about 12 minutes; prints which of 15 things it had to show held), `engine/scratch/prefix911.py down` (everything removed). The script refuses
to place a call unless the network is internal, the engine has no default route and no gateway is loaded or on.

### Findings (not changed)

- **Seven-digit dialing is not routed**, before and after, with or without a 9. HUEPC's own hand-built routes never took it either (they took
  ten digits, 1 + ten and +1). The compiler has no local area-code class. HUEPC's numbers are 724, which has an 878 overlay with ten-digit dialing required (from memory, not checked against
  the carrier's rules: Connor to confirm), so the seven-digit form is probably not a valid number there; for a site where it is, it would be a feature.
- **9 + a number was not routed at all before** (480), by the takeover's routes or the hand-built ones: only 9911 was ever matched, and only on
  a transfer. After the change, 9 + any number the site allows goes out as the number, and the premium and Caribbean blocks apply to it too.
- **211, 511 and 811 are not routed, and 411 and 611 neither**, before and after this change set: decision 33 (Connor, 2026-11-14), the
  compiler's list. 711, 311 and 988 are, with or without a 9. (Connor then asked for all five on 2026-12-12, and on 2026-12-13 for 411 to have a switch of its own and stay off: "HUEPC: the N11 numbers", below.)
- **Emergency-911's second life:** before the change, a transfer to 911 (`*870` after a 911 call, `*67911`, `*679911`) went through Emergency-911
  and sent HUEPC's outbound caller ID; after, `photonvox.emergency` and the 911 one. 9911 typed on a phone reached no dial plan; after it reaches
  `photonvox.emergency` on the first hunt too.
- **Not proved:** a real call (nothing was dialed; the carrier, HTC, was never in reach); the desk phones' own settings (a phone's dial plan
  could still stop a 9; none of PhotonVox's provisioning sets one); live-a's state today (the copy is a month old: below).

### Behavior changes (for Connor)

- 9 + any allowed number now goes out; 9911 and 9933 reach the emergency route, from every phone.
- Emergency-911 no longer takes anything; every 911 is `photonvox.emergency`, with each extension's emergency caller ID.
- **From the deploy (step 3) until step 13, a publish of HUEPC is refused** (the engine's own dial plans show Emergency-911 taking 911 on a
  transfer), before anything is written: the version is `failed`, the engine, its cache and PhotonVox's record of it are as they were, nothing is
  put back (this replaces "written, failed, the version before written back", which cleared the cache twice and left the unverified version
  on the engine for the seconds between). The customer API's publish and restore routes refuse the same way for HUEPC's admins; after step 13
  it passes. **After the undo the same holds again: the undo is not a full return to the state before step 3**, because Emergency-911 is on
  again and the read refuses every publish while it is. So Change 2 (step 16) and any emergency fix to HUEPC wait for step 13, or for a
  decision to change this check (open question for Connor).
- A habit prefix is 8 or 9 for the read at every site; no other site's routes change (the read adds results only on a failure).
- `manage protect` prints much more (`would_write`, `forms`, `emergency`); its old keys are unchanged.

### What the copy is, and how it differs from live-a

- **Used:** `~/backups/ct600/fusionpbx-pre-publish.dump`, a `pg_dump -Fc` of live-a's FusionPBX database taken 2026-11-13 23:59, before the
  takeover's first publish. Its HUEPC rows match the fingerprints taken then (`checksum-before.txt`) table by table, but for the extensions'
  SIP passwords, which were replaced. Read from the runner's backup folder only; production was not read.
- **Replayed, with today's code:** adopt, the takeover publish, ten-digit numbers to HTC, the 911 address validated, the five dial plans retired,
  the protections publish. That makes PhotonVox's own record and the protections' rows as today's code writes them: the phone system's id (so
  the ids of PhotonVox's rows), the instance and the document are the scratch's, not production's. The dry run on production is the check.
- **Different from live-a today:** a month of changes (hand edits, phones, numbers); the engine's files and
  its other SIP profiles (the copy runs the stock `internal` and `external` only; `htc` does not run); gateways switched off and their logins
  replaced; the dump holds live-a's other domains too, which the proof never reads. Live-a's global dial plans in the copy are November's (the listen-in codes still on, G1 not run).
- **Removed after the proof:** the engine, its network, the dump copy, the sealed snapshots with SIP passwords, the test database and image.


## HUEPC: the N11 numbers (2026-12-13; code and proofs, nothing run on live-a)

Connor, 2026-12-12: "Please go ahead and add the N11 numbers. No need for 7 digit dialing." So 211, 511, 611 and 811 are dialable from Hickory
Church's phones, like 988, 711 and 311 are, with a 9 optional in front as for every route (9211 works as a habit and is never required).
**411 is not**: Connor, 2026-12-13, "Split 411 onto its own switch, off for now." 411 (directory assistance, usually billed per call) has a
switch of its own, off by default and off for Hickory, and turns on later with one more command (DEPLOY.md, E5). Decision 33 had left all five
unrouted (411 and 611 by decision, the others until he said so); ARCHITECTURE decision 34 now routes the four and holds 411 back behind its own
switch. Seven-digit dialing is not added and nothing else about how any other form routes changes (the table below is the proof). Production
steps: docs/DEPLOY.md, step 13 (E2-E3 with `--information on`) or block E4, and E5 for 411; branch `hickory/n411` (the first version, one switch
for all five, was `hickory/n11`, merged at ec3a52a and never deployed).

### The design, and why

- **Two document switches, two routes of their own.** `calling.information` (default off) makes the compiler write the outbound route
  `photonvox.information` (`compiler/compile.py`; the numbers in `compiler/classes.INFORMATION`: 211, 511, 611, 811): the pattern
  `^(?:9)?(211|511|611|811)$` (the 9 is whatever the site's outside-line prefix is; none, 8 or 9), sent as `$1`, the three digits as dialed,
  through the service upstreams (the instance's `service` list, else its national one), the same gateways, caller ID and send as 988, 711 and
  311 (`photonvox.service`). `calling.directory_assistance` (default off) writes, the same way, `photonvox.directory` for `classes.DIRECTORY_ASSISTANCE`
  (411): the pattern `^(?:9)?(411)$`, the same gateways, caller ID and send. FusionPBX orders: information 115, directory 116, after emergency
  (100), block (105) and service (110), before national (120); the two patterns share no number, so their order between themselves does not
  matter. Both need the extension class `service`, which every extension has and a door station has not, so **no extension row changes** when
  either is switched on (proved: the rows of all 119 tables below).
- **Why 411 is a route of its own and not a pattern added to the information route.** Either would give the same calls. A separate route
  makes each switch exactly "its dial plan exists or it does not": turning 411 on or off adds or removes one dial plan and its 17 details and
  rewrites **no** row of the information route (a pattern added to `photonvox.information` would rewrite that route's XML and its destination
  detail, two changed rows, every time 411 is toggled, and the rows E2 writes for Hickory would then differ from the ones E2 writes if 411 is
  later added: a drift check and a dry run would show "changed", not "new", for something that is purely additive). The order table gets one
  entry (116) and **moves no other route**: the builder's order for an international route counts the routes before it in the plan, and now
  leaves out both the information and the directory route (`fusionpbx.py`; proved: the international routes' rows are the same with either, both
  or none on). Emergency reads and `taken_by` are per route and unchanged: the emergency read looks for the first route that takes each of
  911, 933, 9911, 9933, and neither N11 route can match them (below). The cost is one more dial plan on a system that has 411 on, which is the
  point of a separate switch. A surgical off switch on the engine (disable one dial plan) also works for 411 alone.
- **Where they go on the HTC trunk: out as the three digits, like 988.** The service route's `send: $1` is what carries 988, 711 and 311 today,
  and the gateway's `nanp10` format only shapes the ten-digit routes' capture, so a three-digit number is sent as three digits. **Whether HTC
  takes 211, 511, 611 or 811 that way is not known** (nor 411, when it is on): nothing in the repository or the restored copy shows a
  three-digit call to HTC completing (HUEPC's hand-built routes took ten digits, 1 + ten and +1; 988, 711 and 311 have never been dialed to HTC
  from PhotonVox), and nothing was dialed here (the copy's network is closed, its gateway off). A number HTC does not take fails that call only.
- **Cost and fraud: classes the document can switch off, both off by default, an owner's change to switch on.** 411 (directory assistance) is
  typically charged per call, can connect the caller onward, and nothing here prices or caps a call: the spend breaker is not built
  (ARCHITECTURE §15, audit VOX-B-8). So none of them is folded into `photonvox.service` (always on, locked, for every phone system), and 411 is
  not on the information switch either: Connor wants it off while 211, 511, 611 and 811 are on. The compiler has per-class switches (`national`,
  `toll_free`, international per country); this adds two more, written as the route's existence, so a document that never says either compiles
  to exactly the plan it did before (a unit test compares the whole plan, for each switch and both). Switching either on counts as widening
  what may be dialed (`policy.widened`: "211, 511, 611 and 811 switched on" and "411 (directory assistance) switched on (it can cost per call
  and connect onward)", each its own line), so it needs `vox.calling.policy` (owners) in the app; closing either is anyone's. **New phone
  systems get both off** (the model default, the importer's document, the templates): only a document that says so, here HUEPC's through
  `protect-apply --information on`, has the four, and only one that says `directory_assistance` has 411. A readoption keeps each switch
  (`takeover.with_draft_settings`) and invents neither. There is no per-extension class in the document (every extension has the same
  `toll_allow`), so a per-phone restriction is not lost; the block route (105) sits before them, but **an organization's own blocked numbers do
  not apply to these codes**: the block list takes `+` and a country code or a ten-digit number, so no entry can match the bare three digits
  (`+411` matches `+411` and `011411`, not `411` or `9411`; `+1411` needs ten digits). The only control is the switches.
  **What 411 can still do when it is on**: directory assistance can connect the caller onward to a number it finds, and that second leg is
  the carrier's: PhotonVox's block list never sees it. See the 411 caveat in DEPLOY.md after E4.
- **What happens to a document that had `calling.information` on before the split (the migration rule).** The one switch used to mean all five.
  Nothing was ever published with it on (the first version of this change, `hickory/n11`, was merged and not deployed; production's PhotonVox
  does not have the code; HUEPC's document does not have the key), so **no data is migrated and `directory_assistance` is simply off**: a stored
  document, draft or version, that says `information: true` and says nothing of `directory_assistance` now means 211, 511, 611 and 811 on and
  411 off (the model's default; the document's schema allows the missing key). The visible effect for such a draft (a scratch or staging one
  from the n11 branch): its next publish removes 411 from `photonvox.information`'s pattern (a changed row, in the dry run) and writes no
  directory route; it never gains 411 silently. A version stored from the n11 code that is published again (`republish`) compiles the same way.
  To keep 411 there, say `--directory-assistance on` (E5) or set the key in the document. `takeover.with_draft_settings` keeps what the draft
  has and never invents either key. A unit test pins the rule (`test_a_draft_that_had_the_one_switch_on_before_the_split...`).
- **911 safety.** The emergency route is the first and locked; no N11 code is 911 or 933, each pattern is anchored (`4111`, `94111`, `99411`,
  `811811`, `8911` and the rest of a list in `tests/unit/test_n11.py` do not match either), and with the 9 before it `9911` and `9933` are
  the emergency route's, not these. The publish's two emergency reads (from the plan and from the engine's own dial plans, 911, 933,
  9911 and 9933, from every extension, on a first hunt and on a transfer) pass with either route on and with both (unit-tested for every
  combination and prefix), and the scratch proof placed all four before and after: unchanged between the stages and the one change. The routes
  add no check of their own (nothing ever calls an N11 number in a publish).
- **No extension, no menu, no feature code.** The document's validation already reserves the N11 codes as extension numbers (and with an outside
  prefix before them: `validate.SERVICE_CODES`), an extension is one of `[1-8]` then one to four digits so a 9 never starts one (HUEPC's are
  100 to 108 and 701; the main menu is 900, a different number from 9211), and none of the 30 destination patterns in the standard features'
  contract (`api/app/engine/defaults/fusionpbx-5.5.12.json`) matches an N11 form with or without a 9 (checked by running each
  pattern on the ten forms). On the copy, no engine dial plan took any of the ten forms before the change (the table: "no route, 480").

### The change set, and what it writes

The runbook's way: ONE change (DEPLOY.md, E2-E3), `protect $HUEPC 101 --outside-prefix 9 --information on Emergency-911`, then the same words
with `protect-apply`, then one publish. `--information on|off` and `--directory-assistance on|off` are new on `protect` and `protect-apply`
(`manage.protect_options`); only `--information` is given for Hickory. Alone, on top of the 9 and the retirement, 211/511/611/811 are E4
(`protect $HUEPC 101 --information on`), and 411 is E5 (`protect $HUEPC 101 --directory-assistance on`).

What each writes on HUEPC's engine, exactly (the dry run's `would_write`, equal to the rows that changed in a snapshot of all 119 tables):

| command | rows | forms of 59 (changed / unchanged) | emergency results |
|---|---|---|---|
| **E2**: the one change with `--information on` (Hickory) | **28: 10 changed, 18 new** | **21 / 38** | 8 ok |
| E2 with `--directory-assistance on` added (not Hickory) | 46: 10 changed, 36 new | 23 / 36 | 8 ok |
| **E4**: `--information on` alone, after the 9 | **18 new, 0 changed** | **8 / 51** | 8 ok |
| E4 with `--directory-assistance on` added | 36 new, 0 changed | 10 / 49 | 8 ok |
| **E5**: `--directory-assistance on` alone, on top of E4 | **18 new, 0 changed** | **2 / 57** | 8 ok |

The 10 changed rows are the 911 change's: `v_dialplans` Emergency-911 `dialplan_enabled` off and the XML of `photonvox.block`, `.emergency`,
`.national`, `.service`, `.toll_free`; `v_dialplan_details` the destination pattern of the four that have one. The 18 new are one route's: a
`v_dialplans` row (`photonvox.information`, or `photonvox.directory`) and its 17 `v_dialplan_details`. The numbers before the 411 split
(one switch for five): 28 rows and 23 / 36 forms for E2, 18 new and 10 / 49 for E4; the two forms of 411 (411 and 9411) are the difference. No extension,
voicemail, number, menu, ring group or time condition row is touched, and turning 411 on or off changes **no row of the information route**.

### Where each form goes, before and after (the one change, 411 off; FreeSWITCH's dial plan log, a SIPp phone as extension 101)

As in "HUEPC: 911 with a 9" above (a closed network, gateways off and unloaded: the bridge fails inside FreeSWITCH, SIP 484; a refusing dial
plan hangs up 603; a call no dial plan takes is answered 480), now with every N11 number with and without a 9, 61 forms placed. Before: the
copy as live-a is (protections version, Emergency-911 on). After: the one change published, `--information on`, 411 off. With 411 on as well
(the fourth and fifth stages below) 411 and 9411 become `photonvox.directory (sends 411), 484` and nothing else in the table moves.

| dialed | what | before | after |
|---|---|---|---|
| `911` | 911 | photonvox.emergency (sends 911), 484 | same |
| `933` | 933 address read-back | photonvox.emergency (sends 933), 484 | same |
| `9911` | 9 + 911 | no route, 480 | **photonvox.emergency (sends 911), 484** |
| `9933` | 9 + 933 | no route, 480 | **photonvox.emergency (sends 933), 484** |
| `8911` | 8 + 911 | no route, 480 | same |
| `8933` | 8 + 933 | no route, 480 | same |
| `99911` | 9 9 + 911 (not a form) | no route, 480 | same |
| `91911` | 9 1 + 911 (not a form) | no route, 480 | same |
| `2125550123` | ten digits | photonvox.national (sends 2125550123), 484 | same |
| `12125550123` | 1 + ten digits | photonvox.national (sends 2125550123), 484 | same |
| `+12125550123` | +1 + ten digits | photonvox.national (sends 2125550123), 484 | same |
| `5550123` | seven digits | no route, 480 | same |
| `92125550123` | 9 + ten digits | no route, 480 | **photonvox.national (sends 2125550123), 484** |
| `912125550123` | 9 + 1 + ten digits | no route, 480 | **photonvox.national (sends 2125550123), 484** |
| `95550123` | 9 + seven digits | no route, 480 | same |
| `82125550123` | 8 + ten digits | no route, 480 | same |
| `8005550100` | toll-free | photonvox.toll_free (sends 8005550100), 484 | same |
| `18005550100` | 1 + toll-free | photonvox.toll_free (sends 8005550100), 484 | same |
| `98005550100` | 9 + toll-free | no route, 480 | **photonvox.toll_free (sends 8005550100), 484** |
| `9005550100` | premium 900 | photonvox.block (hangup CALL_REJECTED), 603 | same |
| `99005550100` | 9 + premium 900 | no route, 480 | **photonvox.block (hangup CALL_REJECTED), 603** |
| `7249765100` | premium NXX-976 | photonvox.block (hangup CALL_REJECTED), 603 | same |
| `97249765100` | 9 + premium NXX-976 | no route, 480 | **photonvox.block (hangup CALL_REJECTED), 603** |
| `8765550100` | Caribbean (Jamaica) | photonvox.block (hangup CALL_REJECTED), 603 | same |
| `98765550100` | 9 + Caribbean | no route, 480 | **photonvox.block (hangup CALL_REJECTED), 603** |
| `3405550100` | USVI (national) | photonvox.national (sends 3405550100), 484 | same |
| `7875550100` | Puerto Rico (national) | photonvox.national (sends 7875550100), 484 | same |
| `988` | 988 | photonvox.service (sends 988), 484 | same |
| `9988` | 9 + 988 | no route, 480 | **photonvox.service (sends 988), 484** |
| `711` | 711 | photonvox.service (sends 711), 484 | same |
| `9711` | 9 + 711 | no route, 480 | **photonvox.service (sends 711), 484** |
| `311` | 311 | photonvox.service (sends 311), 484 | same |
| `9311` | 9 + 311 | no route, 480 | **photonvox.service (sends 311), 484** |
| `411` | 411 | no route, 480 | same |
| `9411` | 9 + 411 | no route, 480 | same |
| `211` | 211 | no route, 480 | **photonvox.information (sends 211), 484** |
| `9211` | 9 + 211 | no route, 480 | **photonvox.information (sends 211), 484** |
| `511` | 511 | no route, 480 | **photonvox.information (sends 511), 484** |
| `9511` | 9 + 511 | no route, 480 | **photonvox.information (sends 511), 484** |
| `611` | 611 | no route, 480 | **photonvox.information (sends 611), 484** |
| `9611` | 9 + 611 | no route, 480 | **photonvox.information (sends 611), 484** |
| `811` | 811 | no route, 480 | **photonvox.information (sends 811), 484** |
| `9811` | 9 + 811 | no route, 480 | **photonvox.information (sends 811), 484** |
| `011442079460000` | international (UK) | photonvox.block (hangup CALL_REJECTED), 603 | same |
| `9011442079460000` | 9 + international | no route, 480 | **photonvox.block (hangup CALL_REJECTED), 603** |
| `+442079460000` | + international | photonvox.block (hangup CALL_REJECTED), 603 | same |
| `100` | extension 100 | local_extension (bridges to the phone) | same |
| `102` | extension 102 | local_extension (bridges to the phone) | same |
| `701` | extension 701 (elevator) | local_extension (bridges to the phone), 480 | same |
| `900` | the main menu | HUEPC Main Menu (ring_ready ) | same |
| `9100` | 9 + extension 100 | no route, 480 | same |
| `9900` | 9 + the main menu | no route, 480 | same |
| `*97` | voicemail | vmain_user (answer ) | same |
| `*732` | recordings | recordings (answer ) | same |
| `*9195` | echo test | delay_echo (answer ) | same |
| `*9411` | recent calls | emergency_recent_calls (lua pin_number.lua) | same |
| `*67911` | hide caller ID, 911 | call_privacy (privacy full) → Emergency-911 (sends 911), 484 | **call_privacy (privacy full) → photonvox.emergency (sends 911), 484** |
| `*679911` | hide caller ID, 9 + 911 | call_privacy (privacy full) → Emergency-911 (sends 911), 484 | **call_privacy (privacy full) → photonvox.emergency (sends 911), 484** |
| `*870 after 2125550123` | redial after 2125550123 | redial (transfers to 2125550123) → photonvox.national (sends 2125550123), 484 | same |
| `*870 after 911` | redial after 911 | redial (transfers to 911) → Emergency-911 (sends 911), 484 | **redial (transfers to 911) → photonvox.emergency (sends 911), 484** |
| `*870 after 9911` | redial after 9911 | redial (transfers to 9911) → Emergency-911 (sends 911), 484 | **redial (transfers to 9911) → photonvox.emergency (sends 911), 484** |

**Reading it:** of 61 forms, 37 are the same and 24 differ: the 16 of the 911 change (the 9 + forms, and 911 re-entered by a transfer), and
the eight N11 forms (211, 511, 611, 811, each with and without a 9: from "no route, 480" to `photonvox.information` sending the three digits).
**411 and 9411 are the same: "no route, 480" before and after**, exactly as before the N11 numbers were ever added. Every other form, with no
9 or with one, goes where it went. Unrouted before and after, as in the 911 section: 9 + an extension (9100), 9 + the main menu (9900), 9 +
seven digits (95550123), 9 + 411 (9411, while 411 is off) and the two that are no form (99911, 91911); `5550123`, seven digits, still routes
nowhere.

### Proofs, on the copy

All of it from one run of `engine/scratch/n411.py run` (the script is the first N11 proof, `engine/scratch/n11.py` before the 411 split, grown by three stages, itself derived from `prefix911.py`: the same engine, SIPp phones,
snapshots and history replay, its own network `vox-scratch-n411` at 172.31.74.0/24 and engine `vox-scratch-n411`) with the real operator commands
in the order of the runbook, in `api/tests/api/test_scratch_n411.py`; results kept on the runner in `~/vox-n411/results/` (mode 700 folder, files
600, no secrets): `results.json` (with `facts`) and `before-after-table.md`. The script's assessment printed 25 of 25 held. The engine was the
restore of the 2026-11-13 dump (`fusionpbx-pre-publish.dump`) with the takeover, the ten-digit numbers to HTC, the validated 911 address and the
five retired dial plans replayed with today's code, as in the 911 proof; read-only from the runner's backup folder, removed after. A snapshot
holds 119 tables. Closed network, gateways off and unloaded, no call left the engine; nothing was dialed.

- **The change (E2-E3 with `--information on`, 411 off):** the dry run twice, the same output, every table identical to before it: nothing
  written; it named 28 rows (10 changed, 18 new), 59 forms (21 changed, 38 unchanged) and 8 emergency results, all ok. The same words with
  `--directory-assistance on` added, a dry run only (twice the same, nothing written): 46 rows (10 changed, 36 new), 23 / 36 forms, 8 ok. The
  apply twice (the same draft), the publish `ready` with 13 checks, all ok (4 inbound and 1 route, `emergency, read` and `emergency, live
  read` for 911 933 9911 9933, none for an N11 number); the second publish wrote nothing; drift `changed`, `missing`, `extra`,
  `hand_built_changed`, `standard_changed` all `[]`.
- **The publish wrote what the dry run named:** the rows that differ between the snapshots, dates and users excepted, are the 28 of
  `would_write`, with the same columns, counted (the script checks it).
- **The forms:** 61 placed, 24 differ (above); the script checks that every differing form is one of the 9 + forms, a transfer that
  re-enters with 911, or one of the eight N11 forms; that each of the eight went nowhere before and goes to `photonvox.information` sending its
  three digits after; **that 411 and 9411 are still unrouted after (the 480)**; that each changed 9 + form goes where the number without the 9
  goes after (the same dial plan, the same action); that 911 and 933 are the same as before; that 911, 933, 9911 and 9933 all take
  `photonvox.emergency` after; and that the six 9 + forms still unrouted are exactly 9100, 9900, 95550123, 9411, 99911 and 91911 (a run that
  routed one of them, or stopped listing one, fails).
- **Undo:** `protect-unretire`, `republish` of the version before, Connor's one command (it returned `Emergency-911`): every table identical to the
  snapshot before the change, dates excepted, **0 rows differ** (the information dial plan and its details gone), drift all `[]`, all 61 forms as
  before (the eight N11 forms at 480 again).
- **The staged way, from that undone state** (also E4): the 9 and the retirement alone (publish `ready`, 13 checks ok; 16 forms differ from before and
  none of them an N11 form: the 911 section's set); then 211/511/611/811 on their own: the dry run (twice the same; 18 new rows, 0 changed, 8 of
  59 forms changed, 8 emergency results ok; and with `--directory-assistance on` added, a dry run only: 36 new, 0 changed, 10 of 59) and the apply
  wrote nothing; the publish `ready`, 13 checks ok, wrote exactly the 18 the dry run named, all new rows of `photonvox.information`; **exactly the
  eight N11 forms changed**, 411 and 9411 stayed unrouted, and 911, 933, 9911 and 9933 did not change; and the engine was then **row for row the
  same as the one change's result** (0 rows differ, every form the same).
- **411 on top (E5):** its dry run (twice the same; 18 new rows, 0 changed, 2 of 59 forms changed, 8 emergency results ok) and its apply wrote
  nothing; the publish `ready`, 13 checks ok, wrote exactly the 18 the dry run named, **all new rows of `photonvox.directory` and not one row of
  the information route**; **exactly 411 and 9411 changed**, each to `photonvox.directory` sending 411; the eight others and 911, 933, 9911 and
  9933 did not move; drift `[]`. Then 411 undone by publishing the version before it: every table as before it (0 rows differ), every form as
  before it, drift `[]`.
- **The information numbers undone** by publishing the version before them: every table as before (0 rows differ), every form as at the 9-only
  state, drift `[]`.
- **Both switches given together, from the 9-only state** (`--information on --directory-assistance on`, E4 with both): the publish `ready`, 13
  checks ok, drift `[]`, and the engine **row for row the same as the two steps** (0 rows differ), every form the same.
- **Unit and API tests** (`tests/unit/test_n11.py`, `tests/api/test_takeover.py`, `engine/tests/test_n411.py`): both switches off by default and
  the whole plan unchanged without either, for each alone and both; each route's gateways, caller ID and capture; the exact four and one
  numbers, no overlap between them or with 911, 933 or the service codes; with either switch on, no form that is not one of its numbers (with or
  without the 9, for no prefix, 9 and 8) routes differently, over every candidate of the prefix proof, and with only the information switch on
  411 and 9411 route as they did before the N11 numbers; the emergency order and reads for every combination; the built rows (the information
  route's rows are the same with 411 on or off, the international routes' orders do not move, no extension row changes); the ten forms in
  `compare.FORMS`; a door station cannot dial them; policy (each switch its own line, each an owner's); readoption (each kept, neither made up);
  the migration rule; `protect`, `protect-apply`, publish, drift and undo for each switch through the real commands against the test engine.

### Findings (not changed)

- **Seven-digit dialing is not added**, as asked. Nothing about it changed.
- **Not proved:** a real call (nothing was dialed; HTC was never in reach); that HTC accepts any of the five as three digits, and what it
  charges for 411; the desk phones' own dial plans (none of PhotonVox's provisioning sets one); live-a's state today (the copy is from
  2026-11-13).
- **The information route's switch is still one for four.** 611 (the carrier's service desk) cannot be left off while 211, 511 and 811 are on;
  it is the same small change as 411's if Connor wants it.

### Behavior changes (for Connor)

- 211, 511, 611 and 811, with or without a 9, go to HTC as three digits from every Hickory phone once step 13 (or E4) is done. **411 does not**:
  411 and 9411 still get the 480 they get today until E5 turns the 411 switch on; then it may be charged per call, uncounted.
- A phone system created or taken over later does not get any of them until its document says so (an owner's change).
- `manage protect` and `protect-apply` take `--information <on|off>` and `--directory-assistance <on|off>`; `protect`'s output adds an `information`
  or `directory_assistance` key only when that option is given.
- A document or draft from the first N11 branch that says `information: true` means the four without 411 (see the migration rule).

## Hickory fully managed (2026-12-13; code and proofs, nothing run on live-a or in the real GDMS)

Connor (2026-12-13): "Let's do option 3 so I can demo an add user/phone flow", then: "This phone will not sit anywhere, really. It'll get enrolled and
then removed." Branch `hickory/full-management`, built from `main` at 28cf04e in `photonvox-wt/hfm`. Decision 35 (ARCHITECTURE.md), the GDMS side in
docs/GDMS.md §4b, the production steps in docs/DEPLOY.md ("Hickory fully managed, stage 1"). Two stages, two sets of commits: **stage 1 enrolls and
removes phones on the taken-over phone system, touching no existing phone or extension; stage 2 (below) takes over the SIP passwords of
Hickory's ten hand-built extensions, one at a time.**

### What the "adopted" refusal protected, and what replaces it

Until now every Add phone at Hickory answered "Phones for this phone system are managed by Photon (it was taken over as it was). Ask Photon to add
one." (`rules.site_refusal`, HTTP 409 `adopted`). Reading the enrollment steps, the takeover and the writer, it stood for three things; each is now its
own rule:

1. **No password is invented or changed on an extension PhotonVox did not build.** The enrollment's account step needs the extension's SIP password and
   PhotonVox holds none for a hand-built one. Now: a *new user's* extension is created by the publish (the writer generates its password like any new row
   and returns it once, sealed in `engine_secret`); for an *existing user* the GDMS account that is already there is found (`sip/account/list`: SIP user id on
   the phone system's server) and reused as it is: **no edit, no delete, no second account**, so the desk phone it serves is not touched (recorded as
   `origin = existing`). Only when GDMS has none is one created, with the engine's own password, read through `photonvox_extension_password` and kept
   nowhere but as a keyed hash (HMAC-SHA256 under a key derived from `SECRETS_KEY`, `crypto.mac`; the table's first version held a plain SHA-256, which is still recognized): a password a person chose by hand could be guessed against an unkeyed hash by anyone who read the database.
2. **Nothing is pushed to a phone that was in GDMS before PhotonVox.** That is the phone's own `adopted` flag, unchanged: the routes refuse retry and removal
   of it and the worker fails any step queued for it.
3. **A removal never takes what was there before.** The removal of a user (below) is allowed only for a user whose phone's enrollment added them.

### The one engine function

`photonvox_rw` cannot read `v_extensions.password` (GATE 1c withholds it; GATE rw grants writes only), and must not gain the column. `engine/live/gate-ext-password.sql`
adds one function: `photonvox_extension_password(domain uuid, extension text) returns text`, **SECURITY DEFINER** with a fixed `search_path`, answering only for a
domain listed in `photonvox_managed_domain` (HUEPC "adopted", a domain PhotonVox added "created": the table gate-rw-scope makes), `EXECUTE` revoked from PUBLIC and
granted to `photonvox_rw` alone. One extension per call; any other domain, an unknown extension or a database without the list answers NULL; `photonvox_ro` may not
run it. `gate-ext-password.sh` (`check`, `apply`, `verify`, `undo`) applies it in one transaction and then runs eight checks (`ok` lines, lengths only, never a value).
`app/engine/passwords.py` is the adapter's side: it cuts every error to its kind (a failed statement's error carries its parameters), so a password cannot reach a log
or a refusal. Without the function (not applied yet), only the case that needs a password (an existing user whose GDMS account is missing) fails, with a plain
sentence; a new user and a second phone on an existing account do not read a password at all.

### Where a phone goes, and what it costs

A phone added at Hickory's site joins **the GDMS site the seven adopted phones are in** ("Hickory United EPC", 836356): `gdms adopt` recorded it as the organization's
node, and a phone at a site that holds adopted phones is placed there (no second site beside it). The SIP server is the one that is there (found by the domain's name).
**911:** an extension created for the phone uses its site's emergency number (`emergency_caller_id_number`, written by the builder like every extension's), and the
site's validated address is the church's: *the phone must be at that address*. The add screen says so in amber before anything is scanned, names the address, and asks the
person to tick "I confirm this phone will be at …" (the API refuses without `location_confirmed`, 422 `confirm_location`; recorded on the phone and in the audit log with the
address). **The tick belongs to what was on the screen when it was made** (site, phone, user, and the address itself) and is gone when any of them changes; another site's address is never
shown while this one loads. **A user with a 911 number of their own** (`caller_id`: an elevator, a second line) presents that number, which is registered at its own site's
address: the confirmation names that address, the audit record keeps it with the number, and a user whose number's address PhotonVox cannot name cannot be chosen for a new phone. **There is no restricted-calling option:** the document and the compiler have no per-user call class (every extension gets the organization's `toll_allow`; only
doors differ), so none was offered and none was invented; the screen says plainly that one phone's calling cannot be limited. (Adding one would be a document field and a
builder change, a small piece of work for a later decision.)

### Removing, and what "exactly as before" means

`DELETE /tenants/{org}/phones/{id}?with_user=true` (the card's **Remove phone and user**) and `manage gdms remove-phone <org> <MAC> --with-user` run the same steps
(`phones/enroll.py`, each recorded in `enrollment.steps`, each reading what is there before it acts). **The order, since 2026-12-20**: `reset_requested`, `user_unpublished`, `credential_done`, `reset_checked` (the wait for the reset), `device_deleted`, `account_deleted`, `records`: the user is off the engine and the password dead before the device is deleted, and the device is deleted only after the reset has ended (docs/GDMS.md section 9). The table lists the steps this section is about:

| Step | Does | Safe to run again because |
|---|---|---|
| `device_deleted` | `device/delete`; "no such device" counts as done | the second try finds it gone |
| `user_unpublished` | a version without the user is queued once (its number kept on the enrollment) and waited for: the writer deletes the extension and voicemail rows the last publish wrote, and clears `directory.<ext>@<domain>` | the user is no longer in the published document; a version already queued is waited for, never queued twice |
| `account_deleted` | `sip/account/delete` of the account **this enrollment created** (`origin = created`); one GDMS already had is refused; no record means nothing to delete | "no such account" counts as done |
| `records` | the stored password and PIN (`engine_secret`), the account's record | already deleted is fine |

It is **refused** (409, with the sentence) for an adopted phone; for a phone that is still being added or removed; for a user the phone's enrollment did not add; for an extension the
takeover bound to a hand-built row (`original_extension`: the adoption's id for it is not the id the builder derives from the phone system); for a user another live phone uses; for a
user the rest of the document names (a ring group, a menu, a number, a page: the document without them must still compile); and (when the engine's login can count them) for a box that
holds voicemail messages, which the adapter cannot delete (it never deletes messages). **The checks run at the request and again when the step runs, and the step runs them before it deletes the phone in GDMS**, so a refusal never leaves a phone that is gone from GDMS and still on the phone system. Also refused: a second phone for a user whose removal with their phone is queued or stopped (their extension may leave the phone system at any moment), and for a **safety user** (an analog adapter, or a user named Elevator, alarm, fire, panic: FreeSWITCH keeps one registration per extension, so a new phone's registration would replace the adapter's, and an adopted adapter cannot be put right from here). Removing the phone alone (the second phone of an existing
user) deletes the device and nothing else. A failure leaves the phone `ready` with "Removal stopped: … Remove it again to finish."; **a removal with the user that stopped after the user left the phone system is finished with the user by either button** (plain Remove included: the route and the operator command carry `with_user` over, and the person finishing it need not hold the right to build, since nothing is published any more), so no GDMS account, sealed secret or record is left behind. A user whose add never published (the add failed) is also taken out of the builder's draft by their removal, or the next publish of the draft would create their extension. Who asked for a removal (the person, or the operator's command) is recorded on the enrollment: the removal's publish and its audit records name them, not whoever added the phone. The operator command prints the plan on `--dry-run`.

What is **not** removed, said plainly: Hickory's call history keeps the demo phone's calls (call records are history); a voicemail message left for the demo extension (refused first);
the GDMS organization's site and SIP server (they were Hickory's); and the phone's own memory: **a phone removed alone keeps its extension's password until it is reset** (the old decision-13 gap), so it can still sign in as that extension from anywhere, ring with its calls, and a 911 call from it sends the extension's emergency number and the church's address. The Remove confirmation and DEPLOY.md (H5 step 6) say so (unplug it and factory reset it); rotating the password after a phone-only removal (the stage 2 mechanism, for an extension PhotonVox holds) is **not built**. The user's removal closes the gap for a user taken with it, since the password dies with the extension.

### Proof, on a copy of the engine (scratch engine `vox-scratch-hfm`, closed network)

`engine/scratch/hfm.py` (derived from the earlier proofs; `api/tests/api/test_scratch_hfm.py` is its test): the 2026-11-13 dump of HUEPC's database restored whole into a scratch FusionPBX 5.5.12
(every gateway switched off, every SIP password replaced, a closed network with no way out), the history replayed with today's code (takeover, ten-digit numbers to HTC, the validated 911
address, the five hand-built routes retired, then the runbook's one change: a 9 before every number, Emergency-911 retired, 211/511/611/811 on), PhotonVox's roles as live-a has them
(`gate-1c`, `gate-rw`, then `gate-rw-scope` with its 31 checks and `gate-ext-password` with its 8, all `ok`), GDMS the fake (`tests/fake_gdms.py`) made to look as the operator left HUEPC's (the SIP
server, an account for each of the ten extensions with the engine's own password, seven phones adopted read only: six desk phones and the elevator's HT801), and SIPp phones registered over SIP. 120 tables are snapshotted at each step.
**14 of 14 things the run had to show held for stage 1 (stage 2's ten follow below):**

| What the run had to show | Held |
|---|---|
| The new user's enrollment wrote exactly **one extension row and one voicemail row** on the engine; the other 118 tables the same (dates excepted) | yes |
| The extension's password was generated by the adapter (24 characters) | yes |
| The new phone registers over SIP with the generated password (200) and **not** with a wrong one (403) | yes |
| An internal call works both ways between the new phone and a desk phone (SIP 200, FreeSWITCH's own log: `local_extension`) | yes |
| 911 and 9911 from the new extension take `photonvox.emergency` and show the extension's emergency caller ID (the site's number, +1 and ten digits); the bridge fails at the closed network: **nothing was dialed** | yes |
| A national call from it reaches `photonvox.national` (fails the same way) | yes |
| **Enroll then remove the new user and phone: every table as before** (0 rows differ in 120 tables, dates excepted; no file differs); the extension and its box are gone | yes |
| The demo phone unplugged cleanly (unregister, 200); the removed extension no longer registers (403); nothing of it is registered | yes |
| Six probe calls (internal, 911, 9911, national, 988, 211) go exactly where they went before the demo phone | yes |
| A **second phone for an existing user** (101): no engine table changed; it registers on the extension and a desk phone's call to it is answered | yes |
| Removing that second phone: every table as before | yes |
| The extension number is **reusable** (enrolling again gave 109 again), and a removal that **stopped half way** (GDMS refused the account's deletion, once) was finished by Remove again: every table as before | yes |
| After all of it, every probe call goes where it went at the start | yes |
| The test's assertions: drift clean (all five lists empty) after every step; GDMS back to exactly its first state (no site, server, account or device left over); no `edit`, `delete` or `server/add` to any account or phone that was there; **HUEPC's adoption (its record) and its seven adopted phones (six desk phones and the HT801) exactly as they were** | yes |

Files: nothing under FusionPBX's and FreeSWITCH's folders differs after enroll-then-remove (`a2`: `{}`); FreeSWITCH's own directory cache files `/var/cache/fusionpbx/directory.<ext>@<domain>`
appear after **any** registration, call or sign-in check (extensions 100 and 101 after the second phone's step, 102 as well in the stage 2 steps, in the run's snapshots `a3`, `a4`, `b1`, `b3`, `b4`, `b5-undone` and `c1`; the
snapshots `a2`, `a5` and `a6` have none) and nothing PhotonVox wrote; a cache file is what the engine would make for any call, and the next publish or a cache clear removes them.

**Where each part was proved:** the engine side (rows, registration, calls, 911, drift, the closed network) on the scratch engine as above; the HTTP routes, the rules, tenant isolation of every route, the
step-by-step and half-way paths against a database-shaped engine and the fake GDMS in `tests/api/test_phones_taken_over.py`, `test_enroll_steps.py` (100% branch coverage of `rules.py`,
`enroll.py`, `engine/passwords.py` and `routes/phones.py`); the web in `phones.test.tsx` and screenshots at 1440x900, 820x1180 and 390x844. **Not provable offline:** that the real GDMS
accepts one account on two devices' lines, deletes an account by id as the reference says, and pushes an edit (stage 2). Nothing was written to the real GDMS (reads with `~/keys/gdms-tools` only
for shapes); production, CT 600, CT 610 and PhotonID were not touched.

### Behavior changes (for Connor)

- Add phones works at Hickory (after the deploy and the 911 change: a publish of HUEPC is refused until Emergency-911 is retired). A new user is a real extension on the real engine, with a real password, until removed.
- The add screen asks for a confirmation of the address for **every** phone, at every organization (the API refuses without it): a small change for everyone.
- `DELETE …/phones/{id}` still deletes the phone alone; `?with_user=true` is new. The card has a second button only when the user may go with it.
- A second phone on a shared extension reads "Registered" only when GDMS also says its own line is Up.
- A phone added at a site that holds adopted phones joins their GDMS site.

### Stage 2: taking over a hand-built extension's SIP password, one extension at a time

Hickory's ten extensions were built by hand and their seven phones were adopted read only. To make an existing extension *managed* (so that remove, reassign and
replace work on it through the normal flow), PhotonVox takes ownership of its SIP password by a **controlled rotation**: `manage gdms manage-phones <organization>
--extension N --dry-run | --apply | --undo | --finalize [--wait S] [--reboot] [--elevator] [--other-line-ready]` (`phones/convert.py`; `engine/passwords.py` for the engine side; migration
0019, the table `password_rotation`, the system's own). **Never automatic, one extension per run, no call in progress, the Elevator only with an explicit flag, and `--other-line-ready` (someone on site with another line to call 911 with) for every rotation that starts.**

**The checks** (each a plain yes or no; any no stops the run before anything is written; the dry run prints all thirteen): the phone system was taken over and is published;
the extension is a user of it; its extension is a hand-built one and PhotonVox holds no password for it yet; it is not a safety phone (a Grandstream HT-series analog adapter, or
a user named for what it is: elevator, alarm, fire, panic: the Elevator's HT801 on 701 is refused unless `--elevator` is given); exactly one live phone is on it and it is adopted;
GDMS has its account on the phone system's server; the phone is online in GDMS; the engine's password can be read (the function is applied); vox-agent answers and can clear the
cache; nobody is on a call on the extension (vox-agent's `live` channels); the phone is registered on the engine now (so its return can be seen); no publish is queued or running;
no other extension's rotation is under way.

**The sequence, and why this order.** The new password is made (24 random letters and digits) and **both** are sealed beside the record *before* anything is written (the old so an
undo is exact, the new so a run that stopped goes on with the same one). Then:

1. **The engine first:** `v_extensions.password` of that row only, and only if it still holds the old one (compare-and-set: the row is locked `for update` before the compare, so a change made at
   the same moment is waited for and then seen, never written over), then the extension's `directory.<ext>@<context>` cache entry is cleared through vox-agent. FreeSWITCH keeps a registration that
   exists until it expires, so the registered phone **stays registered and still rings**. **What it does not do (proved, 2026-12-13): it cannot call out.** FreeSWITCH challenges every INVITE
   of a registered phone against the directory password (`auth-calls`), so from the engine's change until the phone has applied GDMS's push, a call placed **from** the extension, 911
   included, is refused (403); the same call with the password the engine holds goes through. That is why every rotation asks for `--other-line-ready`, and why DEPLOY.md says never to
   run one when 911 from that phone could matter.
2. **Then GDMS:** `sip/account/edit` with the new password (the account's own names kept as found), which GDMS pushes to the phone.
3. **Verified within a bound** (180 s, `--wait`, and at most one look past it: each look at GDMS has no retries and an 8 s timeout, where the client's own are two retries and 15 s a try, so a slow GDMS cannot stretch it by minutes): GDMS says the phone is online and *synchronized* (`isSynchronized`), its line 1 is `Up` (`device/account/status`), **and a fresh
   registration was seen on the engine**: the time left on the extension's Grandstream registration rose by more than the clock explains between two looks, which only a new
   REGISTER can do, and which can only have succeeded with the new password. An old registration still counting down is never taken for success. (With `--reboot`, a GDMS reboot task
   is asked for once, halfway, if the phone has not come back by then.)
4. **Not back in time, any step after the engine changed failing, or the run interrupted (SIGHUP, SIGTERM, SIGINT: caught for the length of the run, the first one stops the wait, later ones are only noted): the old password is put back by itself, and the command exits 1 saying so.**
   The put back **reads the engine first** and writes nothing unless the engine still holds one of the two passwords this rotation knows (someone changing the extension in FusionPBX meanwhile is never written over,
   and GDMS is never told an old password the engine will then not take); then GDMS, then the engine, back to back. A step that fails says which side holds which password and what to run
   next, and the rotation stays `applying` (never a traceback, never a state nobody can read). After the put back **the phone is looked at again**: online in GDMS, line 1 Up, a registration on
   the engine. A phone that never took the new password has nothing to re-register, so a registration that was already there counts, and the report says so (and when it will lapse); a phone that
   was not seen exits with `phone_registered: false`. `--undo` looks the same way (a rotation that never reached `done` no longer reports "back" without looking). A restored rotation keeps **no
   sealed password** (the old one is the extension's live, hand-built password, held nowhere by design; the new one is dead).
5. **Done:** the new password is sealed as the extension's `engine_secret` (how PhotonVox keeps every password it made), GDMS's account is recorded as PhotonVox's (`origin created`, the hash
   of the new password), the phone is no longer adopted. `--undo` puts the old password back everywhere (and the phone back to adopted); `--finalize` forgets the old password.

*Why the engine first.* GDMS's reference documents neither when an edited account reaches the phone nor what a phone does with it; it documents only the two fields that say whether a device is
synchronized (`isSynchronized`, `syncFailureMsg`) and a reboot task. So the order has to be safe whether GDMS pushes at once or only at the phone's next provisioning:

| | Engine first (this) | GDMS first |
|---|---|---|
| GDMS pushes at once | the phone's registration stays valid until it applies and re-registers; a refresh that lands in the few seconds between the engine's change and the phone's would be refused once and succeed after | the phone applies within seconds; the engine is changed right after: usually no gap, but a failed engine write leaves a phone that offers a password the engine refuses |
| GDMS pushes later | the phone keeps its old password **and its valid registration**; it fails only at its next refresh if it still has not fetched | the same, with the engine changed a second later |
| The second step fails | GDMS unreachable: nothing reached the phone; the engine is put back and **no phone was ever without a working registration** | the engine write fails: GDMS already told the phone: it breaks until restored |
| A call placed from the phone meanwhile | **refused until the phone applies the push** (the engine has the password the phone lacks; proved) | usually fine: the engine is changed a fraction of a second after GDMS is edited, long before a push can arrive; **but** a phone that applied at once and registered before the engine changed would be refused and lose its registration at its next refresh, which is the worse failure (inbound calls), and GDMS's push timing is the one thing nobody can prove offline |

The way **back** is the reverse (GDMS first, then the engine, back to back, after the engine is read): a phone that never took the new password is told what it already holds; one that did is told the old one, and
the engine is the old one's again before it can offer it. If GDMS cannot be told, the engine is put back only when GDMS was never confirmed to hold the new one; otherwise both stay on the new one (consistent) and the
command says to `--undo` again when GDMS answers. (The engine-first order was kept for the inbound reason above; the cost, the window for calls out, is the price, said plainly and asked about.) **What is unproven** against the real GDMS (and cannot be offline): whether and when an account edit reaches a phone; whether a phone re-registers at once or reboots; that
`isSynchronized` turns 0 and back around an edit; whether the reference's `sip/account/edit` with the fields PhotonVox sends leaves the account's other settings (a voicemail access number, a second server)
as they were. The command assumes none of it: it **verifies, and restores when it cannot**; `--dry-run` first, one extension whose loss is least (not the Elevator), in a quiet hour, with someone able to look at the phone.

**Drift:** the password column is withheld from the read-only login, and the manifest hashes no secret, so the drift check cannot see the change: `manage drift` is all empty before and after (proved; the lists are six once the `watch-outside` baseline exists, and the proof now takes that baseline first, as live-a has it).

**Stage 2's proof, on the same copy** (extension 102, a SIPp desk phone registered over SIP as a Grandstream; the operator's command run for real, in real time, against the fake GDMS; the simulated phone
"follows GDMS": eight seconds after each account edit it registers with whatever the engine then holds, or ignores GDMS, per run). **24 of 24 things held in all** (the 14 above and these 10; the run of 2026-12-13 after the review's fixes, from the same dump, with `watch-outside`'s baseline taken first so that drift has its sixth list):

| What the run had to show | Held |
|---|---|
| Before: the extension registers with its own password (200) and not a wrong one (403); `--dry-run` printed thirteen checks all ok and six steps and **changed nothing** (0 rows differ in 120 tables) | yes |
| **Rotation** (`--apply`): the phone came back after **15 s** (GDMS online and synchronized, line 1 Up, a fresh registration on the engine); **exactly one row of 120 tables differs, that extension's password column**; the new password registers (200), the old is refused (403); a call to the extension is answered by the phone (not voicemail) | yes |
| The simulated phone registered with the new password while the command waited for it (GDMS was edited **after** the engine: steps `engine_changed`, `gdms_changed`, `verified`) | yes |
| **Undo:** the old password is **exactly** back in the engine (compared byte for byte inside the engine), every table as before the rotation (0 rows differ), the old password registers again, the new is refused | yes |
| **A phone that does not come back** (GDMS holds the edit and the phone never fetches it): after the bound (170 s here, long enough for the calls above) the command read the engine, put the old password back by itself, GDMS first then the engine (steps `gdms_restored`, `engine_restored`), exit 1: engine password exactly the old one, 0 rows differ, the phone never lost its registration, the old password registers; the second look after the put back found it online, line Up, registered (the registration that was already there: no new one was seen, and the report says so) | yes |
| **While the engine held the new password and the phone still the old one, the phone's registration kept working:** a call placed to it in that window was answered (200). This is what makes "the engine first" safe for incoming calls | yes |
| **The other direction of the same window (new):** a call placed **from** the extension with the password the phone still holds (the old one) was **refused: 403 for an internal call and 403 for 911**, while the same internal call with the password the engine holds was answered (200). The phone stays registered and rings, but cannot call out until it applies the new password: what `--other-line-ready` is for | yes |
| **Someone edits the extension in FusionPBX while the phone is waited for (new):** the put back read the engine first, found a password that is neither of the two, **wrote nothing** (GDMS was edited once, with the new password, and not told the old one; the engine still held what the person set) and said so (`applying`, no traceback); after the person put the engine right, `--undo` finished it: 0 rows differ from before | yes |
| **A call in progress** on the extension refused the run (`nobody is on a call on this extension`, 2 call legs) and the call stayed up; 0 rows differ. The Elevator (701) is refused without `--elevator`, also with nothing changed | yes |
| **Converted for good** (then `--finalize`): 1 row of 120 tables differs from before the whole proof, that password column; the old password is refused; the managed password registers on a **new phone** (200); the phone is no longer adopted, so Remove deleted it through the normal flow and Add put a phone back on the same user **reusing the account PhotonVox now holds, with no GDMS edit**; drift all empty after every step | yes |

### Stage 2, result: a converted phone is a normal phone (2026-12-17, branch `hickory/normal-tenant`; nothing run on live-a or in the real GDMS)

Decision 35 said that after a conversion "the normal flows apply". The audit of `f8e4a90` found that was half true: `adopted` was cleared, so the badge and the refusal went, but the phone was still "not enrolled" (a
Remove deleted the device only: no reset, no new password, the GDMS account left behind), the extension still read "original" (no user removal), and the page's other restrictions keyed off the whole phone system.
Now (code: `phones/convert.py`, `retire.py`, `enroll.py`, `rules.py`, `routes/phones.py`; migration 0022 `phone.converted_at`; tests `tests/api/test_converted.py`, the unit rules, `web/src/pages/phones.test.tsx`):

- **The representation**: `Phone.converted_at`, set by `--apply` in the transaction that clears `adopted`, cleared by `--undo`, set by nothing else. Nothing converts on deploy or migration; an unconverted phone is unchanged (adopted,
  409). `retire.enrolled` = enrolled by PhotonVox **or** converted. `enroll.original_extension` = hand-built **and** no `engine_secret`.
- **A converted phone's Remove**: factory reset (before the device is deleted), device deleted, a new random password for the extension in the engine only, the GDMS account PhotonVox now owns deleted; the user stays.
  The takeover's rotation row is closed first (old password forgotten) because the table allows one live rotation per extension.
- **A safety line stays Photon's**, converted or not (`rules.kept_safety_line`, `locked: "safety"`, 409 `safety_line`): see GDMS.md section 4b/4c. `--elevator` is still the operator's choice (for the conversion, and for `remove-phone`); nothing in the web can then remove or reset it.

**What was relaxed (it was only conservatism), and what stays (it protects something real).** Every restriction Hickory staff can meet, with its reason in the words they are told:

| Restriction | Now | Why |
|---|---|---|
| "Changed only by Photon" on every phone | Gone for a converted phone; for one not converted: "This phone was set up before PhotonVox took over. Photon needs to take it over once before it can be changed here." | Relaxed by conversion. For an adopted phone it is real: PhotonVox holds none of the hand-built extension's SIP passwords, so it could neither reset it nor stop a removed phone's password working |
| Remove without reset or new password after a conversion | Reset + new password + GDMS account deleted | Was conservatism (decision 35 said "normal flows"); the password is PhotonVox's now |
| Users > Remove refused for a hand-built extension | Allowed once converted (still: no phone, nothing naming them, no messages, not a safety line); the dialog says what PhotonVox cannot see | Relaxed: PhotonVox holds the password. **Kept for an extension not converted** (and for the three of ten with no GDMS phone, which `manage-phones` cannot convert: it needs exactly one adopted phone) |
| Safety lines (Elevator, alarms, HT adapters): no second phone, no user removal, no web removal or reset, an organization or site default never applies; the operator's `remove-phone` needs `--elevator` | Kept, in plain words ("an analog adapter or carries a safety line ... changed only by Photon staff. Ask Photon.") | Real: one registration per extension, and a mistaken Remove would silence the emergency line |
| 911: validated addresses change only through Photon; protections switched only by Photon staff; a publish that would leave 911 on another dial plan is refused; a user with a 911 number of their own whose address PhotonVox cannot name gets no phone | Kept | Real, for every tenant |
| "When nobody answers" asks you to tick before overwriting a hand-set ring time or forward | Kept | Real friction, not a block |
| Hand-built dial plans, menus' direct dial and timeouts, recordings, caller-ID names, hold music, users' own forwarding: kept and watched, never written | Kept | Real: PhotonVox cannot describe them, so writing would lose them |
| "Where calls ring" (Everywhere / app only / desk phone only) and the PhotonVox app's pairing codes unavailable on Hickory | Kept (the page does not offer them; the API says "isn't available on this phone system yet") | Real for now: they need the engine's app gateway (not on live-a) and must not overwrite a hand-set dial string (A1-PLAN D11). Not lifted by a conversion: the rule is the phone system's, not the extension's |
| Start again from a template (Overview, `POST /phone-system/draft/template`) | **New: refused on a phone system taken over in place**, button hidden ("would replace everything set up so far") | A gap the audit found: it would have replaced Hickory's draft with a fresh one. A protection added, none weakened |
| A voicemail box that holds messages blocks its user's removal | Kept | Real, every tenant: the adapter never deletes messages |
| Reboot, Re-provision, Factory reset, Move to another user on the extension page are listed disabled | Unchanged | Not built, for every tenant (not a takeover rule) |
| 911 carrier registration skipped for adopted domains (`service.py`) | Unchanged, **not checked against production** | The comment says "until the protections version"; Connor/Photon should confirm |

**Not done here**: the three extensions without a phone cannot be taken over by `manage-phones` (an operator command to mark a phone-less extension PhotonVox's would be a separate, designed step); replacing a phone or
reassigning a person is not built for any tenant; the real GDMS and the real phone are unproven (docs/DEPLOY.md, the runbook for converting one phone).

**Where each part was proved (stage 2):** the engine and the calls on the scratch engine as above; every branch of the checks, the order, the restore, the stops part way and their continuation, the undo and finalize, the
engine function's compare-and-set and the error cutting, and the operator's command in `tests/api/test_convert.py` and `test_passwords.py` (100% branch coverage of `convert.py` and `passwords.py`) against a model of
a phone (it counts its registration down, fetches what GDMS holds, registers with it) and the fake GDMS in both push modes. **Not provable offline:** GDMS's real push behavior (above).

**To run the proof again** (from the runner, in a checkout; the 2026-11-13 pg_dump): `engine/scratch/hfm.py up <dump>` (a minute), `engine/scratch/hfm.py run <results folder>` (about 7 minutes; prints
which things held), `engine/scratch/hfm.py down` (everything removed). It refuses to place a call unless the network is internal, the engine has no default route and no gateway is loaded or on.

## The Users page: add, edit and remove one user (2026-12-13, branch `ui/users-flow`)

Connor, using Hickory Church's organization: "it doesn't seem there's an easy add user flow." Before this the Users page only imported rows pasted from a spreadsheet;
the one-at-a-time path was hidden in Phones > Add phones ("A new user"). A person changes the **draft**, and the phones get it at a **publish**. Since 2026-12-14 (branch
`ui/users-autopublish`, "Putting a user's change on the phones itself" below) adding, editing and removing one user publishes by itself; anything else waits for the Publish
button as before. The page says what waits (a "Not yet on the phones" mark on each user added or "Change not yet on the phones" changed since the last publish, a banner
counting what waits, and a Publish button in the header).

- **Add user** (primary button, also in the empty page; for `vox.phone_system.build`): Name, Site (chosen already when there is one), Extension (the next free number in the
  pattern the site already uses: Hickory's 100-108 and 701 suggest 109), Email, Direct number (the phone system's numbers nobody else shows), "Also add them to" a ring group
  (as the import does; `everyone` by default), voicemail box on by default. The extension is checked as it is typed against the compiler's own rules (`web/src/lib/users.ts`
  mirrors `document/validate.py` and the importer: 2-5 digits, never 0 or 9 first, no service code or 8/9 plus one, not the site's outside-line prefix, not taken by a user,
  door station or paging group) and said in words; the API checks again on save. The save is the Users page's usual draft save (`PUT /phone-system/draft`): no parallel route.
  Then, in the same dialog, the change goes to the phones itself (below). "Also set up a phone for them" (off; shown to a person with `vox.phone.enroll`) goes on to Phones > Add
  phones with the site and the person chosen (`phones/add?site=<id>&user=<key>`) as soon as the user is on the phones (Add phones lists only users in the published phone system,
  so it waits for the publish, with nothing to press); without the tick, the result offers **Add a phone for <name>**.
- **Edit** (row action; Save is the one confirm): name, email, direct number, voicemail on or off. **The extension is not changeable here**, on purpose: a phone enrolled or adopted for it is set up
  for that number and would have to be re-provisioned; the dialog says to add a new user and remove this one.
- **Remove** (row action; the button in the dialog is the one confirm): the dialog first asks `GET /phone-system/users/{key}/removal`, then says what pressing it does (the extension and
  voicemail box are deleted from the phones and the number can be used again; for a user never put on the phones, nothing on the phones changes). `DELETE /phone-system/users/{key}` takes the user out of the draft and refuses
  (409, with a sentence; `phones/rules.py` `user_removal_refusal`, a critical module): an extension that was there before PhotonVox (`enroll.original_extension`: Hickory's
  100-108 and 701), a safety line (`is_safety`), a user with a phone (added here or adopted: "Remove the phone first", linking to Phones), a user the draft still names (the
  compiler's own `unknown_user` and `unknown_voicemail` for the draft without them, minus what it already found, said as "the ring group “everyone”", "the number “+1…”", "the menu",
  "the door station", "the paging group", linking to Call flows), and a published user whose voicemail box holds messages (as a phone's removal with its user refuses). Both routes
  need `vox.phone_system.build` at the user's site; another organization's user, or one at a site the person cannot build at, reads as "no such user".
- **What waits** is the summary's new `unpublished` (`changed`, `users`, `added`, `removed`, and `other`: the other parts of the document that differ, because a publish sends the whole draft): the draft compared with the version running now (not with a version still being
  published), `protections` left out as it is Photon staff's.
- **A publish asks again** (`service.dropped_refusal`, in `_queue` and in the worker's `_publish`): a version that drops a user the live one has is refused while a phone (not being removed) is on them or their box holds messages;
  a phone is not added for a user taken off the page and not yet published. A draft save may carry `based_on` and is refused (409) when the draft changed since. A user never published leaves their ring groups with Remove.
- **Putting a user's change on the phones itself** (2026-12-14, `ui/users-autopublish`; Connor: "it would be nice if adding a user and phone didn't have this seemingly extra step of
  actually publishing"). Add, Edit and Remove save and then publish, in the same dialog (`components/userChange.tsx`, a hook the page owns, `useUserChange`): the same publish as the
  header button and the Overview (`usePublish`, never a second path), the same refusals, the same automatic put-back. No new setting. The one API change is that `POST /phone-system/publish`
  takes an optional `{based_on}` (the draft's `draft_updated_at`), refused 409 `draft_changed` if the draft moved since, so a change someone else saves between the page's save and its publish is
  never sent unseen (the save already carries `based_on`: two people cannot overwrite each other; tests in `tests/api/test_users_flow.py`, role and organization checks included). Every change to the draft moves `draft_updated_at`, the operator paths too (readopt, protect-apply, the app gateway's ring reset, undo, the demo seed); only the transient in-memory draft of a dry run does not.
  - **Progress and result are said in the dialog** in words (no "publish", "draft" or "compile" for this path): "Adding Dee to the phone system…" with what it is doing (saving, waiting its turn,
    sending to the phones and checking with test calls), then "Dee is on the phone system" with the extension and the test calls, or a failure. The news takes the focus and is a
    `role=status`; a failure is a `role=alert`. Buttons are 44px on a phone. While it works the dialog shows a spinner and a **Close, keep going** button, and says "can't reach the server just
    now" if reading the versions fails. A version the page does not see in the list right after the publish was queued is looked for again (the publish polls while its version is unknown), the page is not locked meanwhile, and after about
    30 seconds it says it was sent but cannot be seen, with the Overview. When the page's change reaches the phones the app column is read again ("Publish first" goes away).
  - **A failure** says "It didn't go through; the phones are as they were." only when the version's error carries what `_fail` records: "version N restored", "removed what it had written",
    "refused before anything was written", or a failure before the engine was reached (`not publishable`, `not published`, `publish failed`). When putting them back failed too it says so ("putting the phones back may not
    have worked. Photon has been told."). An interrupted publish (`recover_interrupted`: PhotonVox stopped while it ran; nothing was put back) and any sentence nobody recognized say "It may not have gone through, and the phones may hold part of it", never "as they were".
    The reason is in plain words (a failed test call is "1 of 6 test calls did not ring where they should; the first was a call in to (724) 555-0110."). The change is kept in the list as waiting, with **Publish again**
    and a link to the Overview. A publish the API refuses before it starts (a version already running, a phone or messages under a removed user, access limited to some sites, `draft_changed`) is "saved, but not on the phones yet" with the
    API's own sentence and **Publish now** where it can help; after `draft_changed` the page reads the phone system again, and **Publish now** reads it again once more and asks about what is there now.
  - **Other waiting changes are never sent silently.** Before saving, the page reads `unpublished` (other users added, changed or removed, by name; `other`: menus, numbers, ring groups...; for an
    edit, the user's own earlier waiting change) and, if anything besides this change waits, asks: "Publishing this also puts N other waiting changes on the phones: ..." with **Publish everything**,
    **Save only (publish later)** and **Back**. After the save the same is read again from its answer: anything not agreed to stops the publish. A phone system with problems, or a version
    running, saves and says why it cannot go yet (a problem found on the page as it was does not hold it: the publish decides on the phone system as the save leaves it, so a change that fixes the problem goes). **Hand changes on the engine** (`status: changed`, or drift changed or missing, the Overview's own warning) are asked about the same way: "The phones were changed by hand on the engine (3 changes, 1 removed). Publishing puts PhotonVox's saved version back over them." with **Publish anyway**, **Save only** and **Back**; a publish never overwrites them unasked. The second question (a saved change being published after all) has no Back, since the change is saved, and reads the phone system again when answered, so anything new since the question is asked about too. A person limited to some sites whose publish the API refuses (`not_allowed_change`) is told to ask an admin of the whole organization.
  - **Closing the dialog does not stop it.** The change lives on the page, not the dialog: Escape or Close while it runs leaves a status on the page (and Edit, Remove, Add and Publish off meanwhile);
    a save refused after the dialog closed is a banner too. The phone tick does not take a person away from the page they closed.
  - **Still by hand:** where calls ring (the selector in the table), imports, and everything outside the Users page; the header Publish and the Overview's keep working, and a "Not yet on the phones" banner says what waits.
- **Not done:** removing a published user still in a ring group needs Call flows first (refused, not worked around); no restricted calling per user (the document has none); changing an
  extension; the removal of a published user whose box cannot be read is allowed (as in a phone's removal).

## Call handling, phase 0: golden rows, stable box numbers, the call-behavior harness (2026-12-17, branch `callrules/w0`; nothing run on live-a or in production)

Groundwork for `docs/CALL-HANDLING-PLAN.md` (Connor's answers to its ten decisions are recorded at the end of that file): nothing in it changes a call, a row or a screen for any phone system that exists today.

### Golden plans and rows, and the zero-row takeover

`api/tests/golden_cases.py` renders four cases, `api/tests/golden/<case>.plan.json` and `<case>.rows.json` hold what today's code makes of them, and `api/tests/unit/test_golden.py` fails on any difference:
the two contract samples (`small-office`, `app-users`), `everything` (a document that uses every part of the model: two sites and time zones, hours with holidays, numbers open and closed, menus with a
recorded greeting, groups of both strategies, every ring mode, voicemail off, three shared boxes, two doors, a page, every calling switch and the blocking lists, both features) and `hickory-shaped`.
Each file holds the plan, or every row the builder writes (secrets by kind), its manifest hashes, each object's meaning, the cache entries and the per-row cache. A later change that alters a plan or a row for a
document that says nothing new fails with the first paths that differ; a change meant to alter them regenerates the files (`VOX_UPDATE_GOLDEN=1 pytest tests/unit/test_golden.py`) and the diff is reviewed.
The one intended change so far, `Box.number` below, shows in the golden files as the number in each plan's box and the changed meaning hash of each box object, and nothing else.
The second intended change (2026-12-21, menu timing): every menu PhotonVox builds waits 8 seconds for a key after the greeting and plays it three times in all (`ivr_menu_timeout` 8000, `ivr_menu_max_timeouts` 3, `ivr_menu_max_failures` 3; `MENU_KEY_WAIT_MS` and `MENU_TRIES` in `app/engine/fusionpbx.py`) before it takes its timeout action; each menu's short greeting (`ivr_menu_greet_short`, played on the repeats) is its long greeting's file, so a repeat is the whole greeting, and is none when there is no speech provider, as for the long one. It shows in `small-office`, `everything` and `telnyx-office` as those three columns plus the short greeting of each menu row and that row's manifest hash, and nowhere else; `hickory-shaped` (adopted rows, kept as the engine has them) is byte-identical.

`hickory-shaped` is the takeover fixture's domain (a menu on the main numbers, a direct number, voicemail off on the elevator, the elevator's 120-second ring time) with values a person set by hand in FusionPBX on
some extensions (ring times 25 and 45, call forwarding on no answer and on busy): more than the real one has. The real one was read (a read-only report, kept on the runner and not committed: `~/vox-callrules/hickory-differences.json`
and the export beside it, 2026-12-17): ten extensions, every ring time 30 except the Elevator's 120, no forward and no Do Not Disturb set on any, no ring group, one menu, voicemail boxes off for 107, 108 and 701. So the plan's
zero-row design needs no put-back for Hickory today: nothing of its own is in the columns call handling will write, except the Elevator's 120.
The takeover's proof is run on it (`takeover.prove`) and its adoption kept as the production code keeps it. Asserted on the build and its manifest (`test_golden.py`): every object is the adoption's own (8 of 8), the rows
emitted are exactly the live rows without the columns phone users keep (the forwards, Do Not Disturb), the manifest is that of the live rows (21 rows), no cache entry, no standard dial plan switched, the hand-set ring
times survive, and a rename of one user changes only that extension's and its box's rows, over their live columns (the contrast). Asserted on the writer (`tests/api/test_zero_rows.py`, a FusionPBX-shaped
database made from the same fixture): **a publish with no new setting writes not one row, inserts, updates or removes nothing, moves no update date in any table, returns no cache entry and no new secret**, twice.
Found while building it: an adopted object that does change is written over its live columns only when the adoption carries `fresh` (the rows the document gave on the adoption day); without it every column is written, a hand-set
ring time included. Production's adoption always carries it (`takeover.prove`); the test helper builds the adoption through `prove` for that reason.

### Shared mailboxes keep their number (`Box.number`)

A shared box's number was its place in the sorted keys (9901, 9902, ...): adding a box could renumber the others, orphaning their messages and any forward that dials them. The document now stores `Box.number`
(9901 to 99999; extensions start 1 to 8, so it never collides with one). **Reading a document that says none**: if none of its boxes has a number, they are numbered 9901 and up in the order of their keys, exactly what the
engine already holds; a box without a number among numbered ones is new and takes the highest plus one. So no row changes for any document that exists today (`test_box_numbers.py`, and the golden rows: `everything` is stored in the old shape; `small-office` was converted to carry its number, and the old shape of it is covered by `test_golden` removing the numbers in memory). Adding or removing a box never renumbers another. The page keeps the number when it edits a box (`CallFlows.tsx`), and a page that sends none cannot renumber: a draft save
fills them from what the page was shown, and what was shown is the draft with the running version's numbers for the same keys (`service.numbered`; also applied when a version is queued, and by the Remove, template, clone and import routes before they save the draft; a cloned box comes without the other customer's number), which also covers a draft saved
before this shipped that had added a box in front of an existing one. Two boxes with one number is a problem that stops publishing (`box_number_taken`, `validate.py`). The compiler's plan carries `number` in each
`voicemail_boxes` entry and the builder uses it; `contract/phone-system/schema.json` (generated), the sample, and `web/src/api/types.ts` changed with it. Not changed: the voicemail box of a user, which is the extension.

### The call-behavior harness (`engine/scratch/callbehavior.py`)

What a call does today when nobody picks up, read from FreeSWITCH's own log and the SIP traces, so the next wave's proofs can assert the same things after a change. A scratch engine (`vox-scratch-crb`, closed network
`vox-scratch-crb` 172.31.83.0/24: no way out of it at all, no gateway loaded or on, every call guarded first) holds the 2026-11-13 dump of the customer's domain (read-only from `~/backups/ct600`), every gateway
off and every SIP password replaced, the history replayed with today's code (the takeover, ten-digit numbers to HTC, the validated 911 address, the five hand-built routes retired, a clean drift check:
`api/tests/api/test_scratch_callbehavior.py` in a container on the network, as the 911 and N11 proofs do it). Then SIPp desk phones (a Grandstream's REGISTER, then an answering, ringing, busy or declining phone, each at an address of
its own) take a call from extension 101's phone to one extension at a time, and each call is read: the caller's responses with their times (`crb-call.xml`), what the callee's phone saw and when (INVITE, CANCEL, BYE), and
the engine's log (the dial plans met, the leg timeout set, what was bridged, why each bridge failed, the Lua handlers run, the voicemail box chosen, the transfers, how each leg ended).
`engine/scratch/callbehavior.py up <dump>` (a minute), `run [<results folder>] [--record]` (about 12 minutes, on a fresh `up`), `case <name>...` (raw readings of single cases, to build a new one), `down`.
It places no call to 911, 933, 988 or an N11 number, only to extensions of the copy; a case that edits the copy (a ring time, a forward, Do Not Disturb, a box switched off) puts it back, and the run checks the
extension and box rows byte for byte after.

**The baseline** (`engine/scratch/callbehavior-baseline.json`, recorded by `run --record` on 2026-12-17, 15 cases; the self-test is `run` again on a fresh engine, compared with it: words and lists exactly, times within
two seconds, five for a phone that is not registered). Today, on the copy (every extension rings 30 s, voicemail boxes on except 107, 108 and the Elevator 701, which rings 120):

| Case | Today |
|---|---|
| picked up | answered in about 0.1 s; no voicemail |
| rings, nobody picks up, box on | rings its ring time (30 s; the leg timeout is `call_timeout`), then **the voicemail box answers** (200) |
| the same, box off | rings 30 s, then the caller gets **480** (the box's Lua runs and finds it off: not a silent hang-up, a 480) |
| busy (486), box on / off | at once: voicemail answers / the caller gets **486** |
| declined (603), box on | at once: voicemail answers |
| phone not registered, box on / off | voicemail answers after about 10 s / **503** after about 3 s |
| the Elevator, nobody picks up | rings **120 s**, then 480 |
| ring time set to 10, box on / off | rings about 9-10 s (9.0 s box on, 9.9 s box off; the setting is honored on the next call after its cache entry is cleared), then voicemail / 480 |
| forward-on-no-answer / busy / not-registered set on the extension | each honored from the row's columns: the forward target rings (after the ring time, at once, at once) and answers |
| Do Not Disturb set, phone registered | the phone never rings; the box answers at once (box on) |

The plan said, from reading the code, that a voicemail-off box gives "a silent hang-up"; observed, it is a 480 after the ring time. Voicemail's own transcription column (`voicemail_transcription_enabled`) exists on this FusionPBX
and is not touched (decision 10: voicemail to email and transcription are a separate design).

Not proven here (wave 1's, as the plan's section 7 says): that a ring time written by the compiler takes effect through a publish; the busy/offline/DND outcomes of any rule PhotonVox writes; a rule against a person's `*72`;
loops; 911 and 933 with every rule set; set, publish, clear, publish (the put-back); drift. The harness gives them the phones, the calls and the readings.

## Call handling, wave 1: the rules, the one resolver, the rows (2026-12-17, branch `callrules/w1`; nothing run on live-a or in production)

The backend of `docs/CALL-HANDLING-PLAN.md` phase 1, with Connor's ten answers (end of that file). The screens are the next wave; this one is the document, the resolver, the compiler, the rows, the writer, the validator, the API
and the proofs on a scratch engine.

### The document

`CallRules {ring_seconds 5..120, no_answer, busy, offline}`, every part optional and absent until someone sets it, on the organization (`PhoneSystem.call_rules`), on a site (`Site.call_rules`) and on a person
(`User.call_rules`); an outcome is a person, a ring group, a menu, a voicemail box (a person's own or a shared one) or `{"hangup": true}` (`ToHangup`: "the call ends", valid only inside call rules, never a number's, menu's or
group's target). `contract/phone-system/schema.json` is regenerated, `contract/phone-system/call-rules.sample.json` shows every layer, `web/src/api/types.ts` has the types. A draft saved by this version holds `"call_rules": null` where
it holds none (the same as `with_box_numbers` did for boxes: nothing is stored that says a setting, so a document that says none builds what it always built; the golden plans and rows did not change, only the takeover's stored document
gained the null keys).

**The site layer was added in this wave** (decision 6: only if cheap). It cost one more layer in the resolver, one field, and its validation shares the code of the other two: well under 15% of the wave. It rides with its site for
who may change it (`policy.touched_sites`); the Sites screen is still phase 3.

### `effective_calls` (`app/document/calls.py`, a critical module)

The one function that resolves the rules, read by the compiler (`plan_calls`), the validator, the sentences (`sentence`, `document_view`), and the monitor (`offline_words`, `offline_by_extension`). Most specific wins, field by field:
person, site, organization, then what FusionPBX does with nothing set (ring 30 seconds, then the person's own voicemail if their box is on, else the call ends).

- `busy` and `offline` fall back, **at each layer**, to that layer's `no_answer` (so a person who says only "if they don't answer: Pat" gets Pat for a busy line and a phone that is off too, over an organization's own `busy`).
- A site with `unreachable: none` hangs up calls to its offline phones, over the organization's `no_answer` and under a rule of the site's or the person's (`Choice.source == "site-unreachable"`; the old column keeps writing it).
- **An outcome that comes from the site or the organization and leads back to the person does not apply to them** (their own extension, or a ring group they are in): "everyone's unanswered calls go to the receptionist" does not send the
  receptionist's own back to her; the next layer down is asked. The same outcome set on the person is an error (`rule_loops_back`).
- Doors have no rules and never inherit. **A safety line never inherits the site's or the organization's rules** (review of wave 1): a user named for what it is (`phones.rules.SAFETY_NAME`: the Elevator, an alarm, fire, panic) keeps its ring time and what it does when nobody answers until someone sets rules on that person; rules on the person always count ("Keep 120 seconds" stores `ring_seconds: 120` on the user; the API tells the screen the engine's value: `engine_ring_seconds`). An analog adapter by phone model (an HT) is not visible to the document, so a differently named adapter line does inherit: name it for what it is, or set its own rules, before an organization default is saved on a live system.
- A built-in ring time other than 30 can be handed in (`built_in=`), so the sentence for a phone system taken over in place says what the engine does ("Calls ring here for 120 seconds...").

### The plan key and the rows

`compile_plan` adds `calls` to an extension's plan entry **only when something differs from FusionPBX**: `ring_seconds` when any layer sets it (30 included: explicit), and `no_answer` / `busy` / `offline` as `extension:`, `voicemail:`,
`voicemail_box:`, `ring_group:`, `ivr:` or `hangup`, left out when the outcome is the person's own voicemail with their box on (what FusionPBX already does). So a document with no rules compiles to the plan it always did.

The builder writes `call_timeout`, `forward_no_answer_*`, `forward_busy_*`, `forward_user_not_registered_*` of `v_extensions`, only the ones named; destinations are built from document keys only, through `check_forward`: a person's extension
(`[1-8]xxxx`), `*99<extension>` or `*99<box number>`, `group-<key>`, `menu-<key>`, `photonvox-hangup`, so 911 and 933 (and 8911, 8933, 988 ...: `SERVICE`, in every mode) can never be one (tested exhaustively: every number of the extension shape against `SERVICE`). A taken-over domain's own ring group or menu is dialed as the extension
the engine gave it (`ivr_menu_extension`, 900 on Hickory), read from the adoption, never `menu-<key>`, which does not exist there (found on the scratch engine: the first proof of a rule to Hickory's menu was a 480); a service
number there is refused. `Builder.transfer()` (numbers, menus, groups, doors) is unchanged: a number or group pointed at an adopted menu still says `menu-<key>`; that predates this wave and is listed under open questions.
`photonvox-hangup` (the hang-up dial plan) is generated for a taken-over domain before its protections version only when a rule needs it.

### Adoption: the writer's half

- **An unset setting writes nothing**: the first publish after this ships writes zero rows for a document that says no rule (`tests/api/test_zero_rows.py`, unchanged and still green, and the golden plans and rows).
- **An explicit value always writes**: the plan key marks the columns named on purpose, and `adopt()`'s merge writes a named column even when the adoption day's build gave the same value (a ring time of 30 on an extension that has 25 by hand).
- **`forward_busy_*` and `forward_no_answer_*` are user state unless the plan names them** (`USER_STATE` is as it was; a row whose plan names them writes them).
- **Clearing puts the adoption day's value back, only where the engine still holds what PhotonVox wrote.** The manifest of each row now records the call-handling columns it wrote and their values (`engine_object.managed`, migration 0021, JSON, null for
  every existing row); the next build puts a managed column that is no longer named back (`Build.conditional`), at the adoption day's value (`Adoption.rows`, which is the adoption-day snapshot: `readopt` is the one operator command that
  replaces it) or, for a row PhotonVox built, at what an unset column holds; the writer drops a put-back whose column no longer holds what was written (someone changed it by hand), which is then theirs. Two things this does not do, by the
  adopted rows' own design (drift is put back): a hand edit of `call_timeout` after the rule was cleared is kept by the publish that clears the rule (the engine no longer holds what was written) and put back to the adoption day's value by the NEXT publish, like any column of an adopted row (tested: `test_a_ring_time_changed_by_hand_while_a_rule_was_on...`); and `forward_all_*`, `do_not_disturb`, `follow_me_*` are never written.
- `norm` (the builder's and the compare module's) reads FusionPBX's `"true"`/`"false"` text as the booleans PhotonVox builds, so a switch kept as text is not rewritten on every publish. **The fingerprints stored in `adoption` (a hand-built row's hash, the global dial plans' and recordings' baselines: `service.extra_hash`) use `compare.stored_norm` instead, which is frozen**: reading the text as booleans there changed 132 of Hickory's 801 stored hashes and would have reported its hand-built and global dial plan rows as edited at the first drift check (`tests/unit/test_stored_fingerprint.py` holds a hash computed before this wave).
- A put-back does not override a column the same version gives another value (the rule is cleared and the site's `unreachable` changes in one publish: the column is written as built; `Builder.put_back`). The manage dry-runs (`protect`, `import-routes`) build with the previous record (`publish.with_managed`) so they list what a publish would put back; the drift check and the 911 pre-read do not need it.
- `manage readopt` is refused while the draft holds any call rule or the engine still holds what one wrote (`engine_object.managed`): the importer reads no rules and would take the engine's current ring times and forwards as the adoption day's, after which clearing could no longer undo them. Clear the rules, publish, then readopt.

### Validation (`app/document/validate.py`) and notes

Each rules block is checked where it is set: unknown person, group, menu or box (`unknown_*`); a **new rule to a switched-off voicemail box is an error** (`rule_voicemail_off`); a person's own rule to themselves or to a group they are in
(`rule_loops_back`); a loop through rules, ring groups and menus (`loop`, one problem per loop, at the setting that sends the call on from the first person in it; a loop of groups and menus alone is the older `_loops`); a rule that ends the
call of a user a 911 call-back number rings (`rule_emergency_callback`, for the person's own or an inherited rule; the site's old `unreachable: none` is not one; one problem for each place the rule is set, naming everyone it reaches, not one for each of busy, off and no answer). A shared box's number may not be the number of a person, a door or a paging group (`box_number_extension`: a box number is 9901 to 99999 and an extension may be five digits starting 1 to 8). **Existing targets** (a number, menu, group or door) at a switched-off box are
a **note** (`notes()`, `voicemail_off`, in `GET /phone-system` as `notes`), never an error, so Hickory's next publish cannot be newly refused. A shared box nobody is emailed about is a note on the rule that uses it (`box_no_email`; the
template's General mailbox has no email, and a rule to it must not be refused in the demo).

### API and who may change what

`GET /tenants/{t}/phone-system/call-rules`: the organization's default and each site's, every person's own rules, what they resolve to and where each part comes from, the sentence (text, seconds a caller can wait, a warning over a minute),
`engine_ring_seconds` ("the phone system has 120 s; not set here"), and `changes`: the people the next publish would change, before and after in words. `PUT .../call-rules` saves the organization's default into the draft
(`based_on` as the draft save). A person's own rules go through the existing draft save. `policy.ORG_WIDE` gained `call_rules`: the organization's default is changed by a person who may build everywhere (owners and admins; a
site-limited admin gets `not_allowed_change`, also through the draft save), a person's and a site's by builders at that site. Removing a user another rule names is refused as before (`user_in_use`: "the call settings of ...").

### Monitor wording

`pane.meanwhile`, `phone_level.offline_calls` and the extension's page take where a rule sends calls to an offline phone from `calls.offline_words` and say it ("Meanwhile, calls to this phone go to the General mailbox."), where the app still
ringing first keeps the app's words.

### The proofs on a scratch engine (`engine/scratch/callrules.py`)

The same engine, closed network, SIPp phones and readings as the call-behavior harness (`callbehavior.py`, now run under its own name `crr` and network 172.31.84.0/24 with `VOX_CRB_NAME` and `VOX_CRB_OCTET`, so two
never meet; without them it is `crb` as recorded), a copy of the 2026-11-13 dump of the customer's domain with the history replayed with today's code (takeover, ten-digit numbers to HTC, validated 911 address, five hand-built routes retired,
clean drift check), then **real publishes** (`tests/api/test_scratch_callrules.py`, in a container on the closed network: the draft saved through the API, `manage publish` through the compiler, builder, writer and vox-agent's cache clear) and
calls from extension 101's desk phone. `callrules.py up <dump>` (a minute and a half), `run` (about 22 minutes), `down`. No call was placed to 911, 933, 988 or an N11 number, or to anything outside the copy; the guard of the first harness runs
first. Results: `~/vox-callrules/proofs/results.json` (kept on the runner, not committed).

Which proofs are demo-critical: section 7 does not mark them; the demo story it gives (set 15 seconds and the General mailbox on one person, call them, show the live sentence; on Hickory, publish and show zero rows) needs 1, 2, 3, 8, 9 and 10.

| # | What | Result |
|---|---|---|
| 1 | ring time 10, 20, 45 through a publish | **passed.** First call after the publish, no cache cleared by hand: the phone rang 9.3, 19.6 and 44.5 s and the leg timeout was 10, 20 and 45; other extensions stayed 30, the Elevator 120. The app dial string keeps `leg_timeout=${call_timeout}` (checked in the source, not by a call: the gateway is not on the scratch engine). |
| 2 | no answer to each kind | **passed** for a person (rings 10 s, then 102 answers, 9.9 s), a shared box (the General mailbox 9901 answers, not the person's own), a ring group (g1, 102 answers), a taken-over domain's own menu (the forward is `900`, its extension, and the menu answers; see "the plan key"), the call ends (rings 10 s, then 408 through the hang-up dial plan, no voicemail), and chained (103 then 104 then 102: answered at 19.2 s, the sum). **A message did not land in the box's row**: the caller's SIPp sends no audio, so FusionPBX records nothing; what is shown is that the General mailbox's voicemail handler answered with the box's id 9901. |
| 3 | voicemail off, with and without a rule | **passed.** With a rule 107 (box off) rings 10 s and 102 answers (baseline: 480 after the ring time); busy, forwards at once to 102 (baseline: 486). Without a rule it is the baseline's `no-answer-box-off`, which the call-behavior harness re-runs. |
| 4 | busy, Do Not Disturb, double hop, `limit_max` | **busy and Do Not Disturb passed** (busy: 102 at 0.2 s; DND set by hand: the phone never rings and the General mailbox answers at 0.1 s). **Double hop observed**: 104 busy to 102 (busy, its own busy rule to the General mailbox), the call followed both hops and the General mailbox answered; FusionPBX's guard only stops the same extension twice. **`limit_max` with `!USER_BUSY`: not run** (needs two calls to one extension at once; this caller places one at a time). |
| 5 | offline phone | **passed for a phone that is really unregistered** (`forward_user_not_registered`): the rule's person answers at 0.1 s, the General mailbox answers at 0.1 s, "the call ends" ends it at 0.1 s (408). **A phone that is unplugged but still registered is not "offline" to FusionPBX** (its registration is good until it expires), and which rule such a call follows is **not settled by the run**. Re-run after the review with two DIFFERENT rules on 105 (no answer: the General mailbox, off: 102 answering), the phone registered and then left: the call was refused with 408 after 3.9 s, the failure handler and the voicemail handler ran, the bridge failed `NO_ANSWER`, and neither the General mailbox nor 102 answered (the SIPp address has nothing listening, so the failure is quick; a real unplugged desk phone gives no such answer). The earlier reading (a probe, not recorded: rang 9.5 s, `[failure_handler] forwarding no answer to: *99102`, voicemail 102 answered) says the no-answer path; it is not in `results.json`, so it is not relied on. What is relied on: the offline rule governs a phone the engine has no registration for; a phone that is only unplugged follows what FusionPBX does for a call nobody answers, for as long as its registration lasts. So the live sentence says "If the phone has been disconnected for a while" (not "is off") for the offline rule, and the screens must not offer `offline` apart from `no_answer` (the "More" fold) until a real unplugged phone has been proved. |
| 6 | a person's `*72` forward beats the rule | **passed with the columns `*72` writes** (`forward_all_*`): 103 answered at 0.2 s, 102 was never called, 104's phone never rang; a publish never touches `forward_all_*`. The feature code itself was not dialed: these phones only answer. |
| 7 | a loop, on the scratch only | **observed**: 103 and 104 forwarding to each other (set by hand, the compiler refuses it): FreeSWITCH followed it for 16 bridge attempts over 53.5 s and then refused the call with 503. No guard stops it sooner: a loop costs the caller about a minute. |
| 8 | 911 and 933 with every rule set | **passed by reading, not by calling** (the operator's rule): with the organization default, busy, offline, no answer and "the call ends" set on four people, the dial plans that take 911 and 933 are byte for byte what they were, and no forward column names 911 or 933; the builder cannot emit one (`check_forward`, exhaustive test over the extension shapes). The emergency route is still `photonvox.emergency`, first. |
| 9 | zero rows; golden plans | **passed.** Publishing the replayed domain's own document writes not one row (every table, update dates included, as before) and the drift check is clean; the document the takeover kept has no rule; at the end of the run the extensions' rows are what they were before the first proof. The golden plans and rows are byte-identical (`test_golden.py`); the zero-row writer test is unchanged and green. |
| 10 | set, publish, clear, publish | **passed.** After clearing, every extension row (all columns but the update date) is what it was, the Elevator's 120 included; the publish after writes nothing; a forward changed by hand after the rule wrote it is left alone when the rule is cleared (the columns still holding what was written go back); and (re-run after the review) the Elevator, a safety line, does NOT take an organization default of 20 s (its row stays 120, everyone else's is 20), while rules set on the Elevator itself count (60 s). |
| 11 | drift | **passed.** A hand edit of a column the rule names (`call_timeout`) is found by the drift check and the next publish puts it back; a person's own `forward_all_*`, which nothing names, is left alone and not flagged. |
| 12 | box numbers | **passed.** Adding a shared box and removing it again changes no other box's number or row id; removing a box leaves the other as it was. (No message row was made on a box: the writer never touches messages.) |

What reading the code got wrong, found by these proofs: (1) the plan's "the plan returns to the adoption meaning, which emits the live row, 45 included" (the row emitted is the adoption-day snapshot, so ring time and offline forward go
back by themselves; the manifest tracking is what the user-state columns and "a hand edit survives" need); (2) a rule to a menu of a taken-over domain was a 480 (its own menu is extension 900, not `menu-main`); (3) the harness's own `none` phone
(unplugged, not unregistered) behaves unlike an unregistered one (above, and the review's re-run: it ends 408 with neither rule applied), which probably explains why wave 0's baseline shows two different "not registered" behaviors (108 never registered and was forwarded at once; the others had registered earlier in the run); not re-run to confirm.

### Not in this wave, and what is open

The screens (Edit user's "When someone calls", Call flows' "When nobody answers", the Users column, the plan summary in Publish, the "Keep 120 seconds" button; the API gives each of them its data) are the next wave; so is the "More" fold for `busy` and
`offline` (the model, resolver, compiler and rows already take them). The importer does not yet read `call_timeout` and forwards into rules for a new takeover (phase 2). Clone leaves the organization's rules as the target had them (a rule to a box,
group or menu the clone replaces shows as a problem to fix, as a person left pointing at nobody does). Outside numbers, per-user hours, ring a mobile, My phone forwarding: later phases. Voicemail to email and transcription: decision 10's own design. A
number, group or door pointed at a taken-over domain's menu still gets `menu-<key>` from `transfer()` (the existing builder; found while proving a rule to Hickory's menu; not changed here because it would change the takeover's "understanding" report and
the golden rows).

## Call handling, wave 2: the screens (2026-12-17, branch `callrules/w2`; nothing run on live-a or in production)

The screens of `docs/CALL-HANDLING-PLAN.md` phase 1 on top of wave 1's document, resolver and rows. The one rule held throughout: **the web app never works out what a setting resolves to.** Every sentence, every "this comes from ..." and every refusal is the API's, made by `app/document/calls.py` (`effective_calls`), the same function the compiler reads.

### What was built

- **Edit user, "When someone calls"** (`pages/UserForms.tsx`, `components/CallRulesFields.tsx`): **Ring for** (first choice "Organization: 25 seconds", or "Site: ..." or "Standard: 30 seconds", whichever the person would get, short enough for a phone's select to show whole; or "A number of seconds", 5 to 120) and **If they don't answer** (first choice the inherited one, named: "Organization: the General mailbox"; then Their voicemail, Another extension, A shared voicemail box, A ring group, A menu, The call ends; the second select picks which). "Their voicemail" is the per-person opt-out of the organization's default (decision 1) and is not offered twice when nothing above sets where calls go, nor while their box is off. A kind with nothing to choose from is not offered. One line says it also covers a busy line and Do Not Disturb (decision 2; a phone that is off follows it too, unless its site hangs up on those calls, and the sentence says so when it does); the split into three is not offered (the unplugged-but-registered phone is unproven: proof 5). The voicemail checkbox says what happens: on, "A caller who gets no answer can leave a message"; off, callers can't leave one, saved messages are kept, and a call nobody answers goes where "If they don't answer" says, or ends. A busy and an offline setting a person already has through the API are kept as they were on Save.
- **The live sentence** is asked of the API as the form changes (`POST /phone-system/call-rules/preview`, debounced 250 ms, an answer to an earlier state ignored): "Calls ring here for 20 seconds, then go to the Office voicemail." (the wording is wave 1's, the plan's section 4; not the "If Pat doesn't answer in 20 seconds..." form of the brief: one sentence everywhere, in the monitor too), with the long-wait warning, **Why** ("The ring time comes from the organization setting; where unanswered calls go comes from this person's own setting."), the problems the change would add (they stop Save: "Pat's voicemail is switched off, so a call can't go there", a loop, ending a 911 call-back user's call) and the notes (a shared box nobody is emailed about). If the preview can't be answered the form says so and still saves everything else.
- **Safety lines and the Elevator** (decision 3): a user named for what it is shows "This is a safety line: the organization's and the site's settings never apply to it. Only what is set here counts." On a phone system taken over in place the ring field reads "Not set (phone has 120 s)" with the line "The phone system has 120 seconds for this phone; it is not set here." and a **Keep 120 seconds** button, which stores `ring_seconds: 120` on the person (nothing is written to the row: it already equals it). Doors have no Edit user and never take the settings; the door form and the card say so.
- **Call flows, "When nobody answers"** (`components/LayerRules.tsx`): the organization's default, the same fields, the sentence ("For everyone with no setting of their own: Calls ring for 25 seconds, then go to the General mailbox."), who uses their own setting (named, linked to Users), the sites that do, the safety lines that keep what they have, how many follow it, "Door stations never use it". Read-only words for someone who may not change the whole organization (`can_edit_organization`) or may not build.
- **Sites** (decision 6: wave 1 built the site layer, so the control is here; it shares `LayerRules` and the preview, about 40 lines of its own): a column "When nobody answers" with the site's sentence ("Same as the organization" or "Its own setting"), and a dialog per site whose first choices read "Same as the organization (25 seconds)".
- **Every change goes to the phones through the one change flow** (`components/userChange.tsx`, `publish.tsx`: no second path). `ChangeSpec.rules` marks a change to the organization's or a site's setting (`verb: 'edit'`, no key); the same progress, the same question about other waiting changes, the same failure and "kept" wording. Its own change is not "another change": `GET /phone-system` now names the part (`unpublished.other` gets `call_rules` for the organization's default and `site_call_rules` for the sites', and `sites` no longer includes a site's call setting), and `otherChanges(..., skip)` leaves it out of the question. Both parts have words ("the unanswered-call setting", "the unanswered-call settings of sites").
- **API** (small): `POST /phone-system/call-rules/preview` `{scope: user|site|organization, key, call_rules, voicemail}` answers `{problems, notes, view | layer}` for what the draft would be with those settings put in (only what the change would add; nothing saved; builders only; a site-limited builder may preview only their sites' people and sites). `GET /phone-system/call-rules` gained `organization_view` and `site_views` (`calls.layer_view`: the default's sentence made by the resolver for a made-up person with nothing of their own at that site, who follows it / has their own / keeps their own, and `inherited`: what "same as above" stands for) and, for each person, `safety` and `inherited`. **A bug of wave 1 was found by the first preview test and fixed**: a sentence (`sentence`, `offline_words`, the monitor's wording) for a draft whose rule names a box or person that is no longer there raised a `KeyError`, which would have made `GET call-rules` a 500 for any draft with such a rule (a box removed in Call flows while a rule used it); it now says "a voicemail box that is not there" / "someone who is not there" and the problem is shown beside it.
- **Words** (`lib/callrules.ts`): one place for the kinds, the labels and `outcomeNoun`; `lib/users.ts` has the two new part names.

### Not in this wave

The "More" fold for busy and offline (the document, resolver, compiler and preview already take them), the Users table's "If no answer" column, the "Unanswered calls will go to ..." line under Add user's voicemail checkbox (the Add dialog got no new field: it inherits the organization's default; the line would have said the wrong thing for a person named Elevator), per-member ring times, outside numbers, voicemail to email and transcription (decision 10).

### Verified, and how

Web: `npx vitest run` (35 files, 791 tests; coverage 98.9/93.9/98.3/99.5, the ratchet holds), `npm run build`, `src/pages/callrules.test.tsx` (27 tests: the form as a document, every choice, the preview's body, problems, notes, the Elevator, read-only, the change flow on all three screens, other waiting changes). API: `tests/unit/test_call_rules.py` and `tests/api/test_call_rules_api.py` (the preview, who may use it, the layer view, the part names) with the whole suite on LXC 800 (`COVERAGE=1`: every test passes, and every critical module, `calls.py` included, is at 100%; the one failure of the first full run was `test_site_scope`'s list of routes, which now names the preview route). Screenshots with `web/scripts/screenshots.mjs` rows `calls-*` at 1440x900, 820x1180 and 390x844, looked at (`web/scripts/fixtures/callrules.mjs`: the fixtures' sentences come from a small stand-in for the resolver, for the picture only). **Not run: any call.** The screens were not driven against the real API in a browser.


### Wave 2 review fixes (2026-12-17)

- **Who sees whom.** The organization's and a site's default (`organization_view`, `site_views`, and the preview's `layer`) list only the people and sites the caller may see; a site-limited administrator no longer gets another site's people (their keys carry their names) or sites. Tests: the viewer test now reads all three, and previews a person and a site of another site (404).
- **A rule that rings a person who is not there** no longer makes `GET call-rules` a 500 (`dest` says "hangup" for it; the draft's problem stops the publish, and the page shows it).
- **"Their voicemail" is written when it is chosen over a setting from the site or the organization** (`plan_calls`), so on a phone system taken over in place it replaces a forward set by hand, and clearing it puts the adoption day's value back (the writer's existing put-back). Chosen where nothing above sets anything, it is still nothing to write (and the form does not offer it there). Contract sample: Ada's opt-out now compiles to `no_answer`/`busy`/`offline` = `voicemail:100`. Proved on a scratch engine (`callrules.py`, proof 13, real publishes and calls): the default replaces a hand-set forward; the opt-out is written and 106's own box answers; cleared, nothing of either is left, and the extension is as it was.
- **Saving a default on a phone system taken over in place asks first.** The preview carries `replaces`: the phones whose hand-set ring time or forward (as on the adoption day) the new default would write over, and what each has; the Call flows card and a site's dialog list them and want a tick. `changes` (GET) carries `set_by_hand` too. A ring time or forward the engine already has with the same value is not listed.
- **"Not set here" only while nothing sets a ring time.** `engine_ring_seconds` is shown only when the person's resolved ring time has no source; with an organization or site ring time it is gone (the next publish writes that one).
- **Save waits for the preview.** Edit user and the default's Save ask the API about the form as it is now when no answer for it is here yet, and do not save the call setting if that fails ("Can't check ... nothing was saved") or if it is refused. A person's other changes still save when their call settings are as they were.
- **The sentence is never stale.** An incomplete form shows "Choose who the call rings to see what happens." or "Fix the ring time to see what happens."; a failed answer shows "Can't check this change just now."; the dimmed sentence is only for the quarter second of a question in flight. A refused Save moves focus to the field with the problem (marked `aria-invalid`).
- **Smaller:** the inherited choices are short ("Organization: 25 seconds", "Organization: the General mailbox", "Not set (phone has 120 s)") so a phone shows them whole; the 44 px touch size covers every call form (also Call flows); the Sites button is "Edit" (the other is still "Change"); the sentence after the lead starts in lower case; the Why line is not shown on the organization's own card; "a phone that is off" left the generic hint (a site that hangs up on those calls overrides it, and the sentence says so).
- **Tests:** the zero-row writer test now also asserts the frozen golden rows and meanings, so a plan change fails it; a Hickory-shaped writer case for the organization default with the Elevator unchanged and for the opt-out; mutants for the people lists, the preview's notes and the engine ring time are killed; web tests for the ring-only change, kinds offered, out-of-order answers, a view-only person on Sites, stale sentences, focus, and the replace list.
