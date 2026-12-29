# PhotonVox operations guide

For whoever runs PhotonVox's servers. It follows the suite's shape (photon-suite OPERATIONS.md §2.11): where it runs, deploy and roll back,
configuration (names only), backups and restore, what is watched, troubleshooting, secrets and rotation, capacity. Then the two A1 pieces
that run on an engine: **vox-gateway** (§9) and **coturn** (§10), and Step 5's **monitor and alerts** (§11, STEP5-PLAN WP11). Written
2026-12-12 (A1-PLAN P12); the exact production steps stay in [DEPLOY.md](DEPLOY.md), the engines in [ENGINE.md](ENGINE.md), the design in
[ARCHITECTURE.md](ARCHITECTURE.md), [A1-PLAN.md](A1-PLAN.md) and [STEP5-PLAN.md](STEP5-PLAN.md).

**State on 2026-12-22, per the deploy records (not read on the hosts):** the cloud, Step 5's monitor and the app's calling run in production. The live engine has vox-gateway, coturn, the
`apps` profile and the Telnyx trunk since 2026-12-20: [LIVE-A.md](LIVE-A.md) says what is installed there, which version, and from which file. Where the
sections below still say "GATE A1a" for the live engine, that gate was passed on 2026-12-20 and 21. Alerts are recorded and not sent until checkpoint B
(DEPLOY.md).

---

## 1. Where it runs

| Piece | Where | Notes |
|---|---|---|
| vox-api, worker, monitor, web, database | The Vultr host `photon-infra-a` (`ssh prod`), `/opt/photon/vox`, Compose project `photonvox` (`docker-compose.yml` + `docker-compose.prod.yml`) | Behind the shared Caddy (`vox.photonind.com`, `api.vox.photonind.com`); DEPLOY.md "Where it runs" |
| FusionPBX + FreeSWITCH (the engines) | The colo: **live-a** = CT 600 (10.10.0.21, production, HUEPC's phones and 911); **staging** = CT 610 (10.10.0.60) | Reached from the host over mgmtnet (overlay 10.2.1.5); ENGINE.md |
| vox-agent | On each engine: CT 600 10.10.0.21:8781, CT 610 10.10.0.60:8780 | Signed operations only; each engine allows its own list (CT 600's: [LIVE-A.md](LIVE-A.md)) |
| **vox-gateway** (A1) | CT 600: devices on `live-a.gw.photonind.com:8443` (10.10.0.21:8443), admin API on 10.10.0.21:8782 (10.2.1.5 only). CT 610: 10.10.0.60:8443 and 10.10.0.60:8782 (LXC 800's dev vox-api only) | §9 |
| **coturn** (A1) | Both engines, on their own address: 3478 (UDP, TCP), 5349 (TLS); relay ports 49152-49407 | §10 |
| The `apps` sofia profile (A1) | Both engines: 127.0.0.1:5190 (SIP), 127.0.0.1:5191 (WS) | Never off the host; A1-PLAN §12.1 |
| The demo | Organization `demo` on CT 610 (production publishes to it as instance `demo-sim`), its simulator on LXC 800 | **A FreeSWITCH restart on CT 610 takes the production demo down** (DEMO.md) |

## 2. Deploy and roll back

- **The cloud (vox-api, worker, monitor, web):** `scripts/deploy.sh` from a clean checkout beside `photon-ui` ([DEPLOY.md](DEPLOY.md), "Deploy a new version").
  It backs up first, builds, runs migrations in the one-shot `migrate` service, starts the rest and waits for health. **Rolling back is not
  a plain redeploy** once a newer migration ran: the old commit's `migrate` fails on a database it does not know; fix forward, or start the
  old images without `migrate` (DEPLOY.md, "Roll back"). Never `alembic downgrade` to undo a step: the chain is 0010 → 0011 (A1) → 0017 (Step 4)
  → 0015 (Step 5) and on, so a downgrade also drops later steps' tables.
- **What a build contains** (December audit VOX-A-10): every image is named by digest and every Python package by version and hash
  (`api/requirements.lock`, `requirements-dev.lock` for the tests; the web has `package-lock.json`), so a commit built again gives the same packages, or
  fails. After a change to `api/requirements*.txt` run `scripts/relock.sh` and commit the locks (`tests/unit/test_pins.py` fails otherwise). `--upgrade`
  takes the newest of everything not pinned there. The images that ran before stay on the host as `photonvox-api:previous` and `photonvox-web:previous`
  (`deploy.sh`): the way back needs no build.
- **A1 lands dormant:** with no gateway set on an instance (`manage set-gateway`), no line is callable, the softphone does not show, and
  `ring` stays at everywhere (A1-PLAN §1). The web image offers the softphone only for the gateway origins it was built with
  (`VITE_GATEWAY_ORIGINS`, empty by default).
- **vox-gateway on an engine:** `gateway/scripts/build.sh` (reproducible: the same commit gives the same SHA-256), then `gateway/install.sh
  <user@host> <key> … --when-idle` (waits until no call is up, then swaps and restarts; the restart drains). **Roll back:** `gateway/install.sh
  <user@host> <key> --rollback --when-idle` (puts `vox-gateway.prev` back after its own `-check`). §9.
- **coturn:** `engine/coturn/install.sh` (§10). Undo: `systemctl disable --now coturn`, then the firewall's undo.
- **The `apps` profile:** `engine/staging/apps-profile.sh check | apply | verify | undo` on staging; `engine/live/apps-profile.sh` (on the
  engine) for CT 600. `apply` never restarts FreeSWITCH by itself; `undo` stops the profile and removes its rows.
- **vox-agent:** `agent/install.sh` (keeps `/etc/vox-agent.env`; since 2026-12-22 it checks the new version on the engine before it swaps, puts the old one
  back when the new one does not come up, and `--rollback` puts the version before in place); `--gateway` adds the gateway's `live`-only secret, `--gateway-off`
  removes it.
- **The order on a new engine** (A1-PLAN §16): the relay drop line, then coturn; the gateway with an empty registry; Opus; the `apps`
  profile; the agent's gateway secret; the cloud deploy; `set-gateway`; proof calls. The gateway goes before the profile: the profile's
  `confirm-blind-transfer` keeps a park's transferor, and only a gateway from P6c on hangs it up.

## 3. Configuration (names only)

- **The cloud's `.env`** (on the host only, mode 600; `.env.example` lists them): `POSTGRES_PASSWORD`, `APP_DB_PASSWORD`,
  `SYSTEM_DB_PASSWORD`, `SECRETS_KEY` (seals engine logins, agent and gateway secrets, SIP passwords), `OIDC_ISSUER`, `OIDC_AUDIENCE`,
  `OIDC_WEB_CLIENT_ID`, `CORS_ORIGINS` (its first entry is also the web origin pairing links name), `DIRECTORY_URL`, `DIRECTORY_CLIENT_ID`,
  `DIRECTORY_CLIENT_SECRET`, `DIRECTORY_NOTICE_SECRET`, `OPS_ALERT_EMAIL`, `FORWARDED_ALLOW_IPS`; the web build's `VITE_API_URL`,
  `VITE_OIDC_ISSUER`, `VITE_OIDC_CLIENT_ID`, `VITE_OIDC_AUDIENCE_PROJECT`, `VITE_DIRECTORY_APP_URL`, `VITE_DIRECTORY_API_URL`,
  `VITE_DIRECTORY_AUDIENCE_PROJECT` and **`VITE_GATEWAY_ORIGINS`** (`wss://host[:port]`, space or comma separated: the browser softphone's
  gateways; the CSP's `connect-src` is written from it; a value that is not `wss://host[:port]` in lower case fails the image build).
- **Monitoring and alerts** (Step 5, §11): `OPS_ALERT_EMAIL` (Photon staff's address: "monitoring stopped", engine and carrier problems,
  the daily summary; empty, they are recorded and not sent), `MONITOR_ALERTS` (`off`, the default: every alert recorded, none sent;
  `staff`: every one to `OPS_ALERT_EMAIL` only, the shadow week; `on`), `POSTMARK_TOKEN` (`on` refuses to start without it),
  `ALERT_MAIL_STREAM` (Postmark's stream for alerts, default `outbound`), `ALERT_PHONE_OR_SITE` (default false: a site's last working
  phone dropping is mailed only by the per-phone alert), `WEB_URL` (the link in alert email, default `https://vox.photonind.com`).
  `RETENTION_DELETE` and the `RETENTION_…` periods (§12: nothing is deleted by default), `LIVE_911_CHECK` (§13: `report` by default),
  `EMERGENCY_BACKUP_AFTER_S` (§14: how long the first carrier may say nothing to a 911 call that has a second way out, 6 seconds) and
  `CARRIER_LOW_BALANCE` (dollars at Telnyx under which staff are told, default 15; TELNYX.md, "The balance").
  `NUMBER_TRANSFERS` (§15: false by default).
  `MAIL_SINK=file:<folder>` (every email to files) is for development; production refuses it. An instance's monitoring settings are in the
  database: `manage set-monitor <instance> [pinging=…] [trunk=<profile>:<key>,…] [app=…] [required=…] [live-every=…]` and
  `manage set-monitor-db <instance>` (the monitor's own read-only login, `photonvox_ro`, from standard input; `off` goes back).
- **An instance's gateway** is set in the database, not `.env`: `manage set-gateway <instance> <admin url> <device url> < secret` (proved
  with a signed status before it is kept; the secret sealed). `manage set-gateway <instance> off [reset-ring]` is the instance's kill switch.
- **vox-gateway:** `/etc/vox-gateway.env` (settings only; A1-PLAN §10.2): `VOX_GATEWAY_INSTANCE_ID`, `_PUBLIC_LISTEN`, `_PUBLIC_NAMES`,
  `_ORIGINS`, `_ADMIN_LISTEN`, `_FS_WS`, `_STUN_URLS`, `_TURN_URLS`, `_TURN_TTL`, `_AGENT_URL`, `_PARK_CODE`, `_PICKUP_TEMPLATE`, `_EMERGENCY`,
  `_REGISTRY_MAX_SILENCE`, `_DRAIN_MAX`, `_MAX_SESSIONS`, `_LOG_LEVEL`. Any other `VOX_GATEWAY_` name refuses to start (so a credential in the
  environment, or a misspelling, is never ignored). Staging's file: `engine/staging/vox-gateway.env`; CT 600's proposal:
  `engine/live/vox-gateway-live.env`. `vox-gateway -check` checks a file without serving.
- **vox-gateway's credentials:** `/etc/vox-gateway/credentials/` (root, 0700; each 0600), handed over by systemd `LoadCredential=`:
  `secret`, `previous-secret` (only during a rotation), `turn-secret`, `agent-secret`, `tls.crt`, `tls.key`.
- **coturn:** `/etc/turnserver.conf` (root:turnserver 0640), written whole by `engine/coturn/install.sh` from
  `engine/coturn/turnserver.conf.tmpl`; its `static-auth-secret` line is the only secret in it.
- **vox-agent:** `/etc/vox-agent.env` (root:www-data 0640): `VOX_AGENT_SECRET`, `VOX_AGENT_BIND`, `VOX_AGENT_OPERATIONS`, `VOX_AGENT_DOMAINS`,
  and with A1 `VOX_AGENT_GATEWAY_SECRET`, `VOX_AGENT_GATEWAY_OPERATIONS=live`.

## 4. Backups and restore

- **The cloud's database** is in the host's nightly encrypted backup (`backup-host.sh`, `vox-db.dump.enc`), and `deploy.sh` makes a sealed
  dump of its own before every deploy (`/opt/photon/backups/vox-deploy/` on the host, the newest five; since 2026-12-22, before that it only
  said so here). Restoring it brings back every app device, link, pairing code and `gateway_push` row. After a restore the next push carries
  `revision = max(previous + 1, unix ms)`, so the gateway takes it even though the restored rows hold an older revision (A1-PLAN D3).
- **The engines:** `engine/live/backup_engine.sh` (sealed to the suite's certificate) and a nightly cron that is not installed (DEPLOY.md, P9). The
  `apps` profile's rows are in FusionPBX's database, so an engine backup carries them; `apps-profile.sh` keeps its own JSON backup of what it
  read before each `apply` and `undo`.
- **vox-gateway keeps no backup of its own, and needs none.** Its state (`/var/lib/vox-gateway`: each domain's registry envelope exactly as
  received, sealed, and `last-contact`) is rebuilt by the next push: `manage gateway-push <org>`, or the sweep within five minutes. A gateway
  that lost its disk serves nothing until then (every connect is 4401: never a wipe).
- **coturn** keeps no state; its configuration is the installer's render, its secret is on the runner (`~/.config/photonvox/turn-<host>.secret`).

## 5. What is watched

- **The cloud:** the containers' health checks (`api` `/healthz`, `worker` and `monitor` heartbeats, `web`) and the host watcher. The
  engines and the customers' phones are watched by Step 5's `monitor` (§11); the worker watches the monitor and emails `OPS_ALERT_EMAIL`
  when it stops, or when an engine goes unread. Platform → Instances shows both.
- **`GET /readyz`** (api): 503 when the database is not at the migration this build expects (a newer one is fine: migrations only add), with
  both revisions; and the ages in seconds of the directory copy's last good pull (`directory.ok_age_s`) and last try (`try_age_s`, normally
  under 300: much older means the worker has stopped).
- **The directory copy:** when no pull has succeeded for 15 minutes the worker emails `OPS_ALERT_EMAIL` "PhotonVox: the directory copy has
  stopped" (then hourly, and once when it is back), whatever `MONITOR_ALERTS` says. Until it is back, a person removed in PhotonID keeps
  their access here. Platform shows the error. If one change cannot be stored, every change after it waits behind it.
- **The worker** runs two loops: `access` (the directory copy, sign-outs to the gateways, the watchdog) and `engines` (publishes, phones, hand
  edits, carriers), so an engine that hangs never holds up a sign-out. Its container reads unhealthy after two minutes in which either loop did
  not finish a pass (a long publish does that too). A job past its limit (15 minutes in `access`, an hour in `engines`) or a loop that died
  ends the process, and Docker starts it again; the log's last line says which ("... ending the worker").
- **Changes that did not go through:** staff's problem `change_stuck` ("a change did not go through"), one per phone system, phone or gateway:
  a failed publish, a failed put-back, a phone's enrollment or removal that failed on Photon's side or is not done after an hour, pushes to a
  gateway failing for ten minutes. Emailed at once unless `MONITOR_ALERTS=off`. Customers read "Photon has been told" only when that email
  really goes (alerts not off and `OPS_ALERT_EMAIL` set), else "contact Photon".
- **911 dialed in the app where the phone's own dialer did not open:** staff's problem `app_dialer_failed`, from the phone's own report, emailed at
  once unless `MONITOR_ALERTS=off`, and put away after an hour. The email says whether PhotonVox placed the call instead; when it did not, check on the
  person first. Then look at that phone (another dialer app, a work profile, no SIM). What phones reported about 911 is in `app_device_event` (the
  confirmed notice, 911 dialed): the digits, the location and the call itself are never in it. At most 100 events a day are kept for one phone.
- **A 911 call made while the monitor was stopped, or could not read the engine,** is told when it can read again, up to a day later, with the time of the call.
- **vox-gateway** (A1-PLAN §10.8): `GET /v1/status` (signed; `manage gateway-status <instance>` prints it with no secret and stores it in
  `pbx_instance.gateway_status`): version, registry (domains, devices, lines, `stale`, last admin contact), FreeSWITCH link (connected, since,
  registrations ok/failed/pending), sessions, calls (active, setup, totals), `security_5m` (auth failures, rate limited, blocked addresses),
  TURN credentials issued, the certificate's `not_after`, presence (watchers, last good poll). The sweep reads it every 5 minutes. The same
  counters are in `/run/vox-gateway/status.json` every 5 s. Unsigned `GET /healthz` and `/readyz` (503 while a domain's file did not open).
  **Not yet alerting:** nothing pages anyone when a gateway is down or stale, and Platform → Instances (Step 5) shows each engine's
  monitoring, not its gateway's status (A1-PLAN §18): look at `gateway-status`.
- **Logs:** `journalctl -u vox-gateway` (JSON lines, `service=vox-gateway`; never SDP, SIP text, credentials, nonces, signatures or pairing
  data; outside numbers as their last four digits). Events worth a search: `connect_refused`, `address_blocked`, `signed_out`,
  `fs_unreachable` and `fs_connected`, `registry_put`/`registry_delete` with a status other than 200, `presence_poll_failed`,
  `presence_stale`, `drain_start`, `listener_failed`, `connection_refused` (an address over the cap on connections before the upgrade; at
  most one line a minute per address), `address_failing` (many failed connects from an office whose apps work: a broken or signed-out app
  there; nothing is blocked), `sdp_refused` (an app sent an audio description the gateway does not pass on: never from our own apps). coturn logs to syslog.
- **On staging:** `scripts/staging-check.sh` before and after every change (A1's checks are listed in its header).

## 6. Troubleshooting

| What you see | Likely cause | Look at, then do |
|---|---|---|
| The Calls page says "Calling isn't available in this build" | The line's gateway origin is not in the web image's `VITE_GATEWAY_ORIGINS` | Rebuild the web image with it (the CSP is written from the same value) |
| Calls page: *Setup needed*, "The phone system's address for calls changed" | `set-gateway` gave the instance a new device URL | The person clicks "Set up again" (a new device; the old one is signed out) |
| Every device: "This browser isn't recognized" (4401 for a minute) | The gateway holds no registry for the domain (a lost disk, a domain file that did not open), or the device's stored host is not in `VOX_GATEWAY_PUBLIC_NAMES` | `manage gateway-push <org>`; `gateway-status` (`registry.domains`); compare the device URL's host with the names. 4401 never wipes a key |
| A line reads *Offline: registry stale* | No signed admin request reached the gateway for `VOX_GATEWAY_REGISTRY_MAX_SILENCE` (7 days) | vox-api's reach to the admin port (mgmtnet grant, iptables), the sweep's errors (`gateway_push.error`). Calls already up continue |
| *Offline: credential refused* | FreeSWITCH refused the extension's password (403, or challenged again) | The extension's password changed on the engine without a publish; republish. Retried every 5 minutes |
| *Offline: engine unavailable* | The gateway cannot reach the `apps` profile | `journalctl -u vox-gateway` (`fs_unreachable` names the reason); `fs_cli -x 'sofia status profile apps'`; on staging, the guard table drops 5060-5099 to 127.0.0.1, which is why the profile is on 5190/5191 |
| The device connects, but calls fail `488` | FreeSWITCH found no ICE candidate it accepts (its candidate ACL: `wan.auto` in production, `rfc1918.auto` on staging) | The device must gather a STUN or TURN candidate; coturn up; `VOX_GATEWAY_STUN_URLS` and `_TURN_URLS` |
| Relay-only networks fail, others work | coturn down, its ports not forwarded, or (behind NAT) the relayed address or the peer not reachable | §10; `staging-check.sh`'s coturn checks; on CT 600 the two `photonvox-a1-turn-local` nat lines (`a1-firewall.sh check` says whether coturn's are live and saved) |
| New devices cannot connect for a while; `connection_refused` in the log | One address (or /64) holds 20 connections that have not upgraded, or all addresses together 1,000 (a scan or an attack; a connection is held at most 10 s) | Connected devices and calls are not affected. The addresses are in the log lines; block one at the firewall if it persists |
| Desk phones do not ring an app user, but the app rings | `ring` is `app` (app only) | Where calls ring, on the Users page |
| A transfer from the app reads "timeout" though it went through later | `confirm-blind-transfer`: FreeSWITCH reports when the target answers, after the gateway's 9 s | Expected (A1-PLAN P6b caveats); the device then hears `bye {transferred}` |
| `set-gateway … off` is refused | A published user rings `app` or `desk`, or a version is queued or publishing | `off reset-ring` publishes everyone ringing everywhere first; or wait for the publish. To stop app calling at once: `systemctl disable --now vox-gateway` |
| localhost blocked on the engine (every gateway request dropped) | FusionPBX's event guard blocked 127.0.0.1 after a wrong password | The `photonvox-local` allow (127.0.0.1/32, applied by no profile) must be there: `apps-profile.sh verify`; unblock 127.0.0.1 in the guard's chains |
| FreeSWITCH must be restarted | (an upgrade, or it hangs) | `systemctl restart freeswitch` with no calls up. It takes 20 s to a minute: the service sleeps 10 s before a start, and an engine that was up for days does not stop within its 45 s limit. Any restart cuts the calls that are up |
| The gateway restarts in a loop | A setting or credential it refuses (it names the setting, never a value), or a sandbox option the container refuses | `journalctl -u vox-gateway`; `/opt/vox-gateway/vox-gateway -check` with the unit's environment; `install.sh --rollback` |

## 7. Secrets and rotation

| Secret | Held by | Rotation |
|---|---|---|
| The gateway secret (admin API HMAC, registry seal) | The engine (`credentials/secret`), vox-api (sealed in `pbx_instance.gateway_secret_sealed`), the runner (`~/.config/photonvox/gateway-<host>.secret`, 0600) | Put the new one in `credentials/secret` and the old one in `credentials/previous-secret` (the drop-in loads it while it exists), restart `--when-idle`, `manage set-gateway` with the new one, then remove `previous-secret` and restart. Both open a seal and verify a signature meanwhile |
| The TURN secret | coturn's `static-auth-secret`, the gateway's `credentials/turn-secret`, the runner's `turn-<host>.secret` | Rerun `engine/coturn/install.sh` with a new runner file (it writes both), then restart the gateway. TURN credentials already handed out stop working at coturn: relayed calls up drop |
| The agent's gateway secret (`live` only) | vox-agent's env (`VOX_AGENT_GATEWAY_SECRET`), the gateway's `credentials/agent-secret`, the runner's `agent-gateway-<host>.secret` | `agent/install.sh … --gateway` with a new runner file, then `gateway/install.sh` (keeps the other credentials). Never equal to the agent's main secret (both refuse) |
| The TLS certificate (devices) | `credentials/tls.crt`, `tls.key` | A restart reads a renewed pair (systemd copies credentials at start): `gateway/install.sh … --when-idle`. `gateway-status` shows `tls.not_after` |
| coturn's certificate | `/etc/coturn/tls/turn.crt`, `turn.key` | `systemctl restart coturn` (drops relayed calls) |
| SIP passwords of app lines | FusionPBX and vox-api (`engine_secret`, sealed); the gateway holds them only for lines with an active device, inside the sealed registry | With GDMS (Step 4, decision 13). A changed password reaches the gateway in the next push |
| Connection tokens (PhotonEntry `vox:entry`, PhotonConsole `vox:read`) | The other product; vox-api keeps a hash | They end by themselves: a year (or 90 days, two years) after they were made. Before that, the organization's admin makes a new one (Settings), gives it to the product, then revokes the old one. **After the end the product gets 401: PhotonEntry can't read the doors, PhotonConsole shows nothing new; phones and intercoms go on.** Staff's daily summary says it 30 and 7 days before, when one has ended, and when one was not used for 90 days. Tokens made before migration 0030 have no end: replace them |
| Device keys | The device alone (non-extractable). vox-api and the gateway hold public keys only | A device signed out is told to wipe (4410); it enrolls anew |
| `SECRETS_KEY` | The cloud's `.env` and its backup | Comma-separated rotation list (the first seals, every one opens); pairing codes' HMACs are checked under every key |

Never print one: the installers take secrets on standard input and compare by hash (A1-PLAN §4).

## 8. Capacity

- **vox-gateway:** about 7.6 MB resident with a handful of devices (L1 on CT 610); in tests about 115 KiB of heap per connected device
  (scenario 20, with fakefs and the fake devices in the same process), so 5,000 sessions fit its `MemoryMax=256M` (`GOMEMLIMIT=200MiB`).
  Limits: 20 connections per address and 1,000 in all before their upgrade (each held at most 10 s), 5,000 sessions, 20 sockets and 30
  upgrades a minute per address (200 and 300 for an address a device has proven itself from in the last 24 hours), 20 messages a second per session; per device 3 calls (16 with
  emergency calls), 10 attempts a minute; 20 per extension and 200 per organization a minute. Registrations are paced at 50 a second.
  L2's 200-device swarm with 8 browser calls (memory and CPU on CT 610) is still to run.
- **FreeSWITCH:** about 2.5% of one core per app call with Opus ↔ G.711 transcoding (SPIKES §2a: 8 calls, 21% of a core on staging's
  Ryzen 3 PRO 5350GE), so about 40 app calls per core. CT 600 has 4 cores and 4 GB shared with desk phones and the trunk: measured before
  GATE A1a (`engine/live/a1-check.sh` prints memory and load).
- **coturn:** quotas 12 allocations per credential and 1,200 in all; 256 relay ports (49152-49407), one per relayed call leg.
- **vox-agent:** presence polls `live` every 2 s per watched domain, at most 4 at once per engine (the agent serves 16).

---

## 9. vox-gateway

The PhotonVox app's calling gateway (A1-PLAN §10): one Go binary beside FreeSWITCH. Devices connect to it over TLS with a device key and
never hold a SIP password; it registers each device to FreeSWITCH's `apps` profile on 127.0.0.1 with the extension's credential, carries
SDP through, and serves from a sealed registry that vox-api pushes.

- **Binary and unit:** `/opt/vox-gateway/vox-gateway` (and `.prev`), `gateway/vox-gateway.service`: `DynamicUser`, credentials only through
  `LoadCredential=`, `StateDirectory`/`RuntimeDirectory` 0700, no capabilities, `ProtectSystem=strict`, a system-call filter, `MemoryMax=256M`,
  `TimeoutStopSec=360`, `KillMode=mixed`, five failed starts in 300 s stop the retries. On CT 600 the drop-in
  `engine/live/vox-gateway-live.conf` makes it yield CPU and I/O to FreeSWITCH.
- **Listeners:** the public one (devices; `wss://<name>[:port]/v1/device` only; TLS 1.2+; HTTP/1.1 only; no keep-alive: every answer that
  is not an upgrade closes its connection; at most 20 connections per address (an IPv6 /64) and 1,000 in all that have not upgraded yet,
  more closed at accept), and the admin one (vox-api; never a wildcard or a public address; every route signed but `/healthz` and
  `/readyz`).
- **What a restart does:** SIGTERM drains (A1-PLAN §10.9): new sockets 503, idle sessions told `going_away` (they reconnect in 2-5 s),
  INVITEs to devices 480 (the desk phone or voicemail carries on), new calls refused except emergency calls; then it waits up to
  `VOX_GATEWAY_DRAIN_MAX` (300 s) for calls to end, ends the rest but emergency calls, and unregisters every device (paced). Desk phones,
  trunks and 911 from desk phones are never touched. **A crash** loses in-call control (hold, transfer, hang-up from the app) but media keeps
  flowing between the device and FreeSWITCH until either side hangs up; the device reconnects and resumes the calls the new gateway holds
  (none after a crash: the app keeps an emergency call up anyway).
- **Kill switches, narrowest first:** sign the device out (the person, or an admin); `manage set-gateway <instance> off` (every app device
  there signed out, the registry emptied); `systemctl disable --now vox-gateway`; the `apps` profile stopped (`apps-profile.sh undo`); the
  web image built with `VITE_GATEWAY_ORIGINS` empty.
- **Updating:** `gateway/scripts/build.sh`, then `gateway/install.sh <user@host> <key> --when-idle` (an update keeps the settings and
  credentials; the same build again keeps `.prev`). Check `gateway-status`'s `version` afterwards.

## 10. coturn

TURN for devices on networks that block UDP (decision 21): coturn on each engine, with credentials the gateway mints per session (TURN REST,
4 h). coturn only checks them.

- **Installed by** `engine/coturn/install.sh <user@host> <key> <listen ip> <media ip> [--test-cert] [--external-ip <public ip>]`: the package
  with its own start held back (its stock configuration relays for anyone), held at its version, the configuration written whole, the secret
  on ssh's input. It refuses to install unless the **relay drop line** is live and saved: coturn checks a peer's address and never its port,
  so without the line anyone holding TURN credentials could reach every UDP port on the media address (snmpd, SIP) over `lo`. Behind NAT
  (`--external-ip`, CT 600) it also requires the two `photonvox-a1-turn-local` nat lines that keep coturn's relay traffic for the public
  address on the host (from the relay ports; from FreeSWITCH's RTP range to the relay ports; nothing else). While `/etc/turnserver.conf`
  names an `external-ip`, `engine/live/a1-firewall.sh apply` refuses any address but that one (a bare `apply` would take the lines away).
- **Peers:** every address is denied but FreeSWITCH's media address (and, behind NAT, its public address); UDP relay only
  (`no-tcp-relay`), no loopback or multicast peers; quotas 12 per credential, 1,200 in all; TLS 1.2+ on 5349.
- **What a restart drops:** relayed app calls only. Direct (non-relayed) app calls, desk phones and everything else carry on.
- **Kill switch:** `systemctl disable --now coturn`, then the firewall's undo (it refuses while coturn runs, because the drop line must stay
  as long as coturn does). With coturn gone, give the gateway no TURN URLs (`VOX_GATEWAY_TURN_URLS=`), or devices are handed servers that do
  not answer.
- **Checks:** `scripts/staging-check.sh` (staging): coturn denies every IPv4 and IPv6 peer, allows the media address alone, listens on the
  engine's address only, takes the shared secret's credentials alone, relays UDP only, and the drop line is live ahead of the lo accept and
  saved.

---

## 11. The monitor and alerts (Step 5)

STEP5-PLAN.md is the design and the as-built record; ARCHITECTURE §14 says what customers and staff see and are told. This section is how
it runs.

- **What runs:** the compose service `monitor` (the API's image, `python -m app.monitor`; 128 MB, about 60 MB used; read-only root, no
  capabilities). One collector at a time: it holds a Postgres advisory lock for its life, so a second one (a deploy's overlap) stands by and
  says so once a minute. Each round, engine after engine (role `active` or `standby`): vox-agent's `status` every 30 s and `live` for each
  published phone system every 15 s (`live_every_s`, 10-30), the engine's call records every 60 s (911) and the usage figures every 300 s.
  It runs the pure rules and writes, in one transaction per engine, `instance_health`, `system_status`, `endpoint_status`, `status_event`
  (on a change only; kept 90 days) and `problem`, then `monitor_state.last_cycle_at`. After each pass the alert sweep records what to email
  (`alert_mail`), and a sender thread sends it.
- **Its reads of an engine** are bounded: 10 s for an agent read (vox-agent 0.3.0 and later answers within 7 s, or with its own error),
  one database connection at a time per instance, cut after 15 s, read only, 10 s per statement. An engine that fails slowly stops its own
  round early (one dark engine costs about 10 s a round, a hung one about 35 s), so the others are still read in time. Its database login
  is the instance's own unless `manage set-monitor-db` sealed `photonvox_ro` for it (a separate connection budget: STEP5-PLAN §9 #5).
- **Its health:** the container's healthcheck (`/tmp/monitor.ok`, failing after 120 s); `GET /platform/monitor` and Platform → Instances
  (its last pass, `running` while under 5 minutes old, the alert mode, whether `OPS_ALERT_EMAIL` is set, the alert emails that failed in the
  last day); each engine's card says "Not read for N minutes" past 5. **Nothing watches itself alone:** the worker checks every minute and
  emails staff "PhotonVox: monitoring stopped" (once, then hourly; "monitoring is running again" after) and "PhotonVox: engines not
  monitored" for an engine whose round keeps failing while the monitor runs. `scripts/deploy.sh` waits up to two minutes for the monitor to
  be healthy and fails the deploy otherwise; `scripts/smoke-stack.sh` checks it beside the worker.
- **Logs:** `docker compose … logs monitor` (lines start `monitor:`; a failed read gives the exception's type, never its message, which can
  hold an address). The engine sees it as `application_name=photonvox-monitor`.
- **Alerts:** each email is recorded (with its words) before it is sent, sent one at a time, and committed as sent at once; a failure waits
  60, 120, 240, 480 s, and the fifth makes it `failed` (Platform, and the next daily summary). Ceilings are counted from the outbox
  (6 an hour and 20 a day per address, 200 an hour in all; 911 exempt). The staff daily summary goes after 08:00 New York time
  (unconfirmed 911 numbers, unrecognized User-Agents, failed emails). The demo organization and simulated engines are never mailed. The
  sender goes by `MONITOR_ALERTS` when it sends: switching to `off` stops what is queued, retries included.
- **Operator controls** (all audited): acknowledge a problem with a note, or snooze a site's alerts (at most 7 days), on the Dashboard
  (`vox.phone_system.build`); an engine's maintenance window on Platform → Instances (staff, at most 2 days ahead). They hold partners'
  email, never staff's and never 911's.
- **Kill switches, narrowest first:** a site's snooze; an engine's maintenance window; `MONITOR_ALERTS=off` in `.env`, then
  `docker compose … up -d monitor worker api` (nothing more is sent; the pane keeps working; the API is recreated too because it reads
  `.env` only when it starts and is what shows the mode on Platform and Settings → Alerts); stopping the `monitor` service (the pane, the
  summary line and the PhotonConsole feed say the status isn't available, nothing opens or closes, and the worker emails "monitoring
  stopped"). None of them touches calls: the monitor only reads the engines.
- **Backups:** its tables are in the cloud database and its backup. A restore starts the rules from the stored state (WP4: a restart
  loses nothing they decide from); a missing state starts again from nothing, which closes nothing.

| What you see | Likely cause | Look at, then do |
|---|---|---|
| Staff email "PhotonVox: monitoring stopped"; Platform: monitor `stopped` | The `monitor` container is down, unhealthy, or every round raises | `docker compose … ps monitor`, its logs; `up -d monitor` |
| Staff email "engines not monitored"; an engine "Not read for N minutes" | That engine's round raises before the rules (a login that cannot be unsealed, a published document that no longer validates, a write refused) | The monitor's log for the engine's name; `instance_health.error` |
| Staff email "a change did not go through ... staff hold this phone system's changes (PUBLISH_HOLD)" | Somebody at that organization saved a change during the hold | Ask them whether it can wait. If not (a wrong 911 address): docs/DEPLOY.md, "Holding an organization's changes", lets one publish through; it takes the release's change along |
| Staff email "a change did not go through", or Overview "Last publish failed" | The engine, its agent or the change itself | The words name the phone system and the reason; the worker's log has the engine's own error. If the previous version could not be put back either, the worker tries again after 1, 2, 4... up to 60 minutes, for a day, then stops: publish or undo by hand |
| Staff email "the directory copy has stopped" | PhotonID's directory is unreachable, its key was refused, or a change cannot be stored | Platform → Directory shows the error; `curl -s https://api.vox.photonind.com/readyz` its age |
| A customer's phones "unknown", "We can't see this phone system right now"; staff problem `monitoring_blind` | The engine's vox-agent does not answer (the agent down, mgmtnet, its firewall line) | `systemctl status vox-agent` on the engine; the agent's port from the host. Customers are not emailed |
| Every phone of an engine says "This engine doesn't ping phones…" | The instance has no `pinging_profiles` | Check that the engine pings (STEP5-PLAN §9 #2), then `manage set-monitor <instance> pinging=internal` |
| Calls from the carrier counted as internal; per-trunk channels empty | vox-agent older than 0.3.0, or no `trunk_profiles` | DEPLOY.md P6, then `manage set-monitor live-a trunk=htc:htc` |
| Recent alerts read "recorded, not sent" | `MONITOR_ALERTS=off` (the default), or no `OPS_ALERT_EMAIL` for staff's | Checkpoint B (DEPLOY.md) |
| An alert email `failed` | Postmark refused it or could not be reached five times | Postmark's activity for the stream; the token |

## 12. How long records of 911 and alert email are kept

`app/retention.py`, daily, in the monitor (December audit VOX-A-11). **Nothing is deleted unless `RETENTION_DELETE` names the kind.** Platform, Records (Photon
staff) and `manage retention` show how many records are past their period and the oldest 50 of them: that is what would go.

| `RETENTION_DELETE` | What | Kept | Setting |
|---|---|---|---|
| `911-calls` | 911 and 933 dialed (the closed problem: who, where, when; also the one that a carrier did not take such a call), and 911 dialed in the app | 5 years after the call | `RETENTION_911_MONTHS=60` |
| `911-confirmations` | the 911 notice a person confirmed | 5 years after the person no longer has the line | `RETENTION_911_CONFIRMATION_MONTHS=60` |
| `911-mail` | alert email that tells of 911 | 5 years | `RETENTION_911_MONTHS=60` |
| `alert-mail` | every other alert email, the daily summary too | 90 days | `RETENTION_ALERT_MAIL_DAYS=90` |

- **Why 5 years** (read at the source, 2026-12-23; not legal advice): no FCC rule gives a period for 911 records themselves. 47 CFR 42.6 wants carriers to keep
  toll records 18 months, and it is unclear whether that covers VoIP. 47 CFR 54.706(e) wants five years for whatever supports the universal service
  contribution. 47 CFR 9.11(b)(5)(ii) wants the confirmations kept and gives no period. **Connor's attorney has to confirm the periods before the 911 kinds
  are switched on.**
- **When the line ended:** the daily look notes the first day on which nothing says that the person has the line (no link and no signed-in device; for a
  phone paired with a code also: the user is in no running version and not in the draft). The five years count from that day, and stop counting when the
  person has the line again. This is noted whether or not deletion is on.
- **Switch one on:** look at Platform, Records first. Then `RETENTION_DELETE=alert-mail` in `.env`, and start the monitor again. The first pass deletes at once;
  after that daily. Each deletion is one line in the audit log (`retention.deleted`: the kind, how many, up to when). It can't be undone, except from a backup.
- Email that still waits to be sent is never deleted. The audit log is append-only and keeps its lines. Other closed problems (a site or phone offline) have no
  period yet. The engine's own call records are not touched. Deleted rows stay in the backups until those are replaced.

## 13. 911 on the engine, read around every publish

PhotonVox reads the engine's own dial plans (rows, never a call) and works out where 911 and 933 would go, in every form people dial (alone, behind an 8 or
a 9), from every extension, on a first try and on a transfer. This finds what the plan can't show: a rule added by hand in FusionPBX that takes 911 first.

| Phone system | Before the write | After the write |
|---|---|---|
| Taken over and protected (Hickory) | A difference refuses the version, engine untouched | A difference puts the version before back |
| Built by PhotonVox, `LIVE_911_CHECK=report` (default) | Kept for staff, the version is published | The same |
| Built by PhotonVox, `LIVE_911_CHECK=block` | As a protected one (not at a first publish: its domain is not there yet) | As a protected one |
| Taken over, not protected yet; or with no extension | Not read | Not read |

- **A difference is staff's problem** `emergency_read_differs` ("a way to dial 911 needs a look"), mailed at once like all of 911. The customer sees nothing.
- **What to do:** look at the engine's dial plans; the words name the rule, its order and what it does. Then `manage check-911 <organization id>`: it reads again,
  and the problem closes when nothing is found. `manage check-911` alone reads every phone system (exit 1 when one differs or can't be read).
- **Before `LIVE_911_CHECK=block`:** `manage check-911` shows nothing, and a few weeks of publishes brought no such email. "911 is right, so
  LIVE_911_CHECK=block would have refused a good version" means that the read before the write was wrong: find out why first. On the golden phone systems,
  with all 32 standard dial plans on, it finds nothing (`tests/unit/test_live911_golden.py`).

## 14. When a carrier does not take a 911 call

For the phones that have a second way out for 911 (docs/911-SECOND-WAY-OUT.md): Platform, 911 shows which do, and through which carriers. Staff get one email
the moment a call goes the second way ("a carrier did not take a 911 call", `emergency_second_way`; for 933 too), and one more if the second carrier did not take
it either. The problem puts itself away after an hour. What to do:

1. **Neither carrier took it:** call the site now. Tell them to use a cell phone for 911 until it is put right.
2. **The second carrier took it:** the call went through, but 911 there now depends on one carrier. Find out what is wrong with the first: its trunk on Platform,
   Instances (`gateway-probe.sh check <gateway>` on the engine), then the carrier's support.
3. **If it will take the first carrier hours:** Platform, 911, "Change", the second carrier first, then publish. A 911 call then no longer waits for the one that is
   down. Turn it back when it works.

How long the first carrier may say nothing (6 to 7 seconds in practice, `EMERGENCY_BACKUP_AFTER_S`, 3 to 20) takes effect for a phone system at its next publish;
until then its drift check lists the route as `waiting`. Before changing it, measure how long the first carrier takes to say anything on ordinary calls.

## 15. When numbers move in from another provider

Platform, Transfers (docs/PORTING.md; only while `NUMBER_TRANSFERS` is on). The numbers move by themselves at the confirmed time; nobody has to press anything. Three emails can come to Photon's own address, each once, and one "back to normal" when it is put right:

| Email | What to do |
|---|---|
| **"a transfer of numbers needs attention"** (`port_attention`) | Open it. The page says what the old provider refused and leads to the field or the paper. Correct it, then a platform administrator sends it again. Telnyx ends it 14 days after the refusal. "Ended at Telnyx, and nobody here canceled it" ("1 of 2 numbers": a part of it): these numbers stay with the old provider, and **the customer must keep that service**; ask Telnyx's porting team why, then start again with them |
| **"numbers that move soon would ring nobody"** (`port_not_ready`) | From three days before. Put the numbers into the phone system and **publish**; a draft rings nobody. Or: the engine has no Telnyx gateway (TELNYX.md, "Going live", step 3) |
| **"numbers that should have moved aren't here"** (`port_late`) | Two hours after the time. Call the number from a cell phone: where does it ring? Still at the old provider: write to Telnyx's porting team on the page, or call, with the order's support key. Rings here, but the page says "moving": Telnyx's account doesn't show it in service on our connection; the worker looks every two minutes, "Look again" at once |

- **911 on that day:** nothing changes by itself. The sites go on showing the number they had. When the moved number is to be a site's 911 number: register it (Platform, Number stock), wait for Registered, change it in the phone system, publish.
- **To stop one:** Cancel, until 48 hours before. After that only Telnyx can, by phone. The customer must not cancel the old service before the numbers are here.
- **A number stays "with the old provider" though it rings here:** the worker didn't read it (the log: `carrier sweep: transfer <id>: …`), or its `state` on the account isn't `active`. `carrier-show` says whether the key is refused.
- **"Somebody, or PhotonVox itself, is working on this transfer right now":** one at a time. It is free again after five minutes at the latest.
- **What is kept:** the signed letters, sealed with `SECRETS_KEY` (two years at least: the rule about moving numbers; nothing deletes them yet, and §12's clean-up doesn't know them). The account number and the PIN are gone when a transfer is over.
  A transfer is in the nightly dump like everything else; without `SECRETS_KEY` its letters can't be opened.

## 16. The app's calling: accepted limits and what is not proven

From the security review and the staging proofs of the gateway (2026-12-12).

**Accepted as it is:**
- A socket that has not signed in yet counts against `VOX_GATEWAY_MAX_SESSIONS` for up to 10 s. A distributed attack from about a thousand addresses could keep new app devices out. Connected devices and
  desk phones are not touched.
- Every device of an organization is told every extension's state (number and available, ringing, on a call or offline; never a name or a caller), across sites. Names come from `GET /me/directory`, which
  follows a person's sites.
- The time a pairing request takes hints at whether a code exists. Codes have 2^40 values, live 15 minutes and are rate-limited.
- vox-api and the gateway would follow a proxy set in their environment (`HTTP_PROXY`). None is set.

**Not proven on an engine, as far as the records say:** `limit_max` with three browsers and an ICE restart after a dropped network (A1-PLAN §12.8, proof 14), the web softphone end to end against a real gateway
(proof 15), 200 devices at once, desk phones' and carrier legs' presence, and **calls that can only go through the relay behind the live engine's NAT** (DEPLOY.md, step A9). Everything about 911 in the gateway is
proven by tests only, by rule.
