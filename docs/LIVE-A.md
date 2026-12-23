# live-a: what is on the live engine (CT 600)

One page to repair or rebuild it from. Written 2026-12-22 for the December audit (VOX-B-9), because the files in this repository still said
"nothing has been run" about things that were running. **Everything here is from our notes of 2026-12-12 to 2026-12-22, not read from the
engine.** The first run of the script at the end turns it into facts; until then treat a line as "should be".

The rule: **whoever changes something on live-a changes this page and the saved record in the same hour** (last section).

## The machine

| What | Value | Since, and by |
|---|---|---|
| Container | LXC 600 on `py`, 10.10.0.21, hostname `fusionpbx`, behind the colo's NAT; Debian 12, 4 cores, 4 GB, 32 GB | by hand, before PhotonVox |
| FusionPBX | 5.5.12 | the same |
| FreeSWITCH | 1.11.1 (`c2c5964`), built from source by the install script | the same. Upgrade: `docs/ENGINE-UPGRADE.md` |
| PostgreSQL | 18.4 | the same |
| Nightly copy | the whole container by Proxmox at 02:15 ET, sealed on the NAS (photon-suite `nas/pbx_pull_backups.sh`) | the engine's own nightly backup (`vox-engine-backup.cron`) is **not** installed |

## What PhotonVox put on it

| What | How it stands | Date | Made by, from |
|---|---|---|---|
| Read login `photonvox_ro`, write login `photonvox_rw` | from 10.2.1.5 only | 2026-11-13, 11-14 | `gate-1c.sh`, `gate-rw.sh` |
| The write login held to its own domains | applied, 31 checks ok | 2026-12-12 | `gate-rw-scope.sh` |
| vox-agent | **0.6.0**, 10.10.0.21:8781 from 10.2.1.5 and from this host. Operations: status, cache/delete, check, live, backup, domain/add, domain/remove, sound; vox-gateway's own secret for `live` | 0.5.0 on 2026-12-12; 0.6.0 and the gateway's secret 2026-12-20; adding domains and `sound` 2026-12-21 | `agent/install.sh`, `vox-agent-live.env`, drop-ins `vox-agent-live.conf` (as `live.conf`) and `vox-agent-live-add-domains.conf` (as `zz-add-domains.conf`) |
| Firewall lines `photonvox-a1-*`, and two NAT lines `photonvox-a1-turn-local` | live and in `rules.v4` | 2026-12-20 | `a1-firewall.sh apply <public ip>` |
| coturn | Debian's 4.6.1, held; 3478 (UDP, TCP), 5349 (TLS) | 2026-12-20 | `engine/coturn/install.sh … --external-ip`, as `coturn-live.conf` was then (without `no-dtls`) |
| vox-gateway | **afd1cea**; devices on 8443, admin on 8782 (from 10.2.1.5); public name **`live-a.gw.photonind.com`**; push over Firebase | 2026-12-20; push 2026-12-22 | `gateway/install.sh`, `vox-gateway-live.env`, drop-in `vox-gateway-live.conf` (as `live.conf`) |
| Certificate for that name | Let's Encrypt, made on the runner (DNS), copied to `/etc/coturn/tls` and `/etc/vox-gateway/credentials`; **renew by 2027-03-20, by hand** (audit OPS-9). Use `--reuse-key`: the Android app pins the key | 2026-12-20 | certbot on the runner |
| Opus (`mod_opus`) | loaded, and in `modules.conf.xml` | 2026-12-20 | `engine/staging/webrtc.sh`'s steps |
| SIP profile `apps` | 127.0.0.1:5190 and WS 5191; the access list `photonvox-local` | 2026-12-20 | `apps-profile.sh apply` |
| Gateway `telnyx`, and Telnyx's two addresses in `providers` | on the `external` profile, signs in by address | 2026-12-20; caller ID fixed 12-21 | `telnyx-gateway.sh apply` |
| SIP text messages off on all six profiles, XML DTDs off | | 2026-12-22 | `engine/live/chat-off/`, `docs/ENGINE-CHAT-OFF.md` |

FusionPBX's own global listen-in dial plans (`*97<ext>`, `*30`) are switched off since 2026-12-12 (DEPLOY.md G1). snmpd was not running (A1 step A1 skipped).

**SIP profiles:** `internal`, `external`, `htc`, `apps`, and two IPv6 ones. **Trunks:** `htc` (by hand, signs in by address, carries Hickory's calls and
911), `telnyx` (Photon's own office). **Domains with phones:** Hickory Church's (taken over in place) and Photon Industries' (the demo office, on Telnyx;
its domain changes when it is started over).

**On the cloud's side for this engine:** `set-gateway live-a` (admin `http://10.10.0.21:8782`, devices `wss://live-a.gw.photonind.com:8443/v1/device`),
`VITE_GATEWAY_ORIGINS` in production's `.env`, `set-own-gateway live-a telnyx`, the mgmtnet grant to tcp/8782. **On the colo's router (Connor):**
8443/tcp, 3478 tcp and udp, 5349/tcp to 10.10.0.21; SIP and audio only from HTC, voip.ms and Telnyx.

**Built since, and not installed:** vox-agent 0.7.0, a gateway with the December audit's fixes, coturn's `no-dtls` and memory limit, the probe
beside `htc`, the refusal of fax servers (`no-fax.sh`) and of commands from the write login (`gate-rw-commands.sh`), the engine's own nightly backup, FreeSWITCH 1.11.5 (staging has it), and after it the two settings for app calls (`app-sound.sh`). Hickory's phones have not been converted (DEPLOY.md, "Converting one Hickory phone").

**Not known, and worth reading at the next visit:** whether the stock `default` user without a password is in `/etc/freeswitch/directory` (if it is, take
it out: it opens the text-message flaw without an account), what `photon_ro` may read of `v_extensions` and whether `kamailio_ro` still exists (DEPLOY.md, "The
engine's database logins"), whether
`gate-ext-password.sh` was applied, and which steps' relay-only calls were made. The script below answers all but the last.

## If it has to be rebuilt

1. Is the whole container's copy good (Proxmox's last three nights, then the NAS)? Restoring that is the fast way, and it brings everything above.
2. Otherwise: a fresh Debian 12, `engine/staging/build.sh`, then `restore_engine.sh` with the last engine backup (ENGINE.md, "Backup and restore").
   A backup made before 2026-12-22 has no vox-gateway and no coturn in it: install those with the table's scripts, the firewall lines first.
3. Compare with the saved record (below) before a phone or a trunk is pointed at it. Until then the church uses cell phones, for 911 too.

## The record, and how to keep it true

`scripts/inventory/setup.sh` reads the engine and prints how it is set up, one line for each thing, always in the same order; `compare.sh` says what is
different from the saved report. It changes nothing and prints no secret. It needs Connor's go, as every command on CT 600.
```bash
ssh py 'pct exec 600 -- bash -s' < scripts/inventory/setup.sh > ~/live-a.setup.new
scripts/inventory/compare.sh ~/live-a.setup.new                       # against engine/live/live-a.setup.txt
```
- **The first time** there is nothing to compare with: read the report against the tables above, correct this page, then
  `cp ~/live-a.setup.new engine/live/live-a.setup.txt` and commit both.
- **Before any change:** the comparison must say `the same`. A difference is something nobody wrote down: find out first.
- **After it:** only the lines you meant to change. Then this page, the copy, and a commit.
- `NOT READ` is not an answer. FreeSWITCH was down, or a table has another name: find out why before you trust the rest.
