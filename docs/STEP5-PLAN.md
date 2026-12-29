**What this is today:** the build plan of the monitoring pane, the alerts and the PhotonConsole feed, all built and live since 2026-12-12; kept because code cites its sections as their specification (each package's "As built" notes win where they differ). Its schedule and open decisions are history. The build guide, the build log and the gate report it names are no longer in the repository. The staging verification (§6) was run up to S5's setup only.

# PhotonVox R1 Step 5: the monitoring pane and PhotonConsole (build plan)

Made from two draft plans (one written for correctness first, one written for the operator first) and three read-only surveys. Wherever the
drafts disagreed, the doubtful claims were checked against the repositories before choosing. Nothing was edited or run to write it. No host,
engine or database was contacted.

**Read with:** ARCHITECTURE §11a, §12, §14 and §18a; [DEV.md](DEV.md);
DEPLOY.md "The live engine"; DEMO.md; SPIKES.md §2b.

**Constraints:**
- **GDMS is not available.** There is no API key, and Step 4 waits for one. GDMS is therefore an optional second source. Everything here works
  without it, and when it arrives it adds information without changing any shape.
- **PhotonConsole (the `pol` repository) is not changed.** §8 describes its side only as a proposal, which needs Connor's go-ahead (GATE 5).
- **Phase A1 is being built at the same time in the same repository.** It takes migrations 0011–0014 and adds app devices. Step 5 provides a
  hook for app devices and imports nothing from A1.
- **Production belongs to Connor.** No command runs on `py`, on CT 600 or on any production instance without his go-ahead for that command,
  read-only commands included. Staging never reaches a carrier. **Nobody places a 911 call.** The 911 alert is proven with fixtures and with
  a written call record. 933 appears only in Connor's own test calls after a production change, as the house rules require.

---

## 0. In short

- **What Step 5 builds:**
  - A collector that reads every engine through vox-agent and stores what it reads.
  - Pure rules that turn those readings into problems, each saying whose problem it is.
  - Built-in email alerts.
  - The pane at its four levels. The customer level is the existing Dashboard.
  - The PhotonConsole feed, served from the same stored readings.
- **Order of work:**
  - WP0: isolation from A1.
  - WP1: the pure rules.
  - WP2: the feed contract.
  - WP3: the agent, the client and the simulator.
  - WP4: the migration.
  - WP5: the collector.
  - WP6: the customer level. This is the first point worth deploying.
  - WP7: alerts.
  - WP8: the extension and phone level.
  - WP9: all customers and Platform.
  - WP10: the Console feed.
  - WP11: the docs and the full test run.
  - Then the staging verification (§6).
- **What runs without Connor:** WP0–WP11 and the staging verification. They touch only the runner, LXC 800 and staging. Staging's agent also
  serves production's demo pane, so any work there is announced first.
- **What needs Connor:** the deploys, a few read-only looks at CT 600, vox-agent 0.3.0 or later on CT 600, the alert recipients and policy, and GATE 5
  (the Console change). The full list is §9.

---

## 1. The starting point (checked 2026-12-11)

| Fact | Where |
|---|---|
| **`live` is allowed on the live engine.** Agent eccbea08 has run on CT 600 since 2026-12-10. Its operations are `status,cache/delete,check,live`, and `VOX_AGENT_DOMAINS` is HUEPC's domain alone. Two things say otherwise and are wrong: the BUILD-GUIDE status table ("0.1.0, no `live`") and one survey's risk note. The agent still reports `VERSION = "0.1.0"` because that constant has never been raised. | DEPLOY.md P2; `engine/live/vox-agent-live.env`; `agent/vox_agent.py:51` |
| Step 5 can start collecting with no change to any engine. `status` and `live` are read-only and allowed on both engines. | `vox_agent.py` `status()`, `live()` |
| **Nothing stores status.** The dashboard reads the engine on each request and caches it for 10 s. `/v1/summary` always says "phones not monitored yet". Nothing writes `PbxInstance.versions`. | `dashboard.py`, `routes/summary.py`, `models.py` |
| `dashboard._phones` counts an extension as online if it has any registration, and ignores `reachable`. A registration outlives a pulled cable until it expires. | `dashboard.py` |
| Hickory's dashboard reads "7 of 10 phones online". Whether the other 3 users have phones at all is unknown. | DEPLOY.md 2026-12-10 |
| **Every PhotonVox engine connection on live-a uses `photonvox_rw`**, which is limited to 4 connections and shared by the dashboard, door-calls, drift and publishing. `photonvox_ro` has its own limit of 4 and no running service uses it. Both roles have a 15 s statement timeout. `photonvox_ro` cannot read `v_xml_cdr.network_addr`. | `engine/live/gate-1c.sql`, `gate-rw.sql`; `service.connect` |
| The worker is one process (its docstring says to keep it so) on a 15 s tick. Its healthcheck fails once the heartbeat is older than 120 s. `HttpAgent` defaults to a 310 s read timeout. A publish with its checks can take tens of seconds. | `worker.py`, `docker-compose.yml`, `engine/agent.py` |
| **Gateway legs are named `sofia/<profile>/…`.** The agent's own test fixture has an outbound gateway leg named `sofia/external/+1212…`. So a gateway id can rarely be read from a channel name. CT 600 takes HTC on its own `htc` profile (5082), so an HTC leg is probably `sofia/htc/…`, which the agent's `gateway` flag (only `sofia/gateway/` and `sofia/external/`) misses. | `agent/tests/test_vox_agent.py:37`; ENGINE.md L17 |
| **The simulator does not answer SIP OPTIONS.** Its answering scenario receives only INVITE, and every demo phone sends the User-Agent `PhotonVox-demo-sim`. One SIPp answers for all 22 phones. The conference room is left offline on purpose. | `sim/scenarios.py`; BUILD-LOG 2026-11-27 |
| **The 2026-12-11 demo outage** lasted about 3 minutes: a profile restart hung, FreeSWITCH was restarted, and all 22 phones came back. It becomes a recorded test fixture (WP1). | BUILD-LOG 2026-12-11 |
| Token machinery exists: the `integration_token` table with a `scope` column, the entry-token routes, `entry_tenant()`, the capability `vox.console.manage`, and the Settings → PhotonConsole tab (still a placeholder). **BUILD-GUIDE §5's `console_token` table is not needed.** | `routes/integrations.py`, `roles.py`, `Soon.tsx` |
| Console reads CT 600 directly today, through `photon_ro` and the shim on port 8780. The production shim reports no channels, so `active_call_count` and `trunk_*_channels_in_use` are not emitted in production now. | Console BUILD-LOG 2026-12-10 |
| Staff should already get a daily summary of unconfirmed 911 numbers (ARCHITECTURE §11a), but **it is not built**. | `emergency.py` |
| The email precedent BUILD-GUIDE §3 names is `photonboard/api/app/alerts.py`. It has NOTIFY_AFTER and RECOVER_AFTER of 5 min, REANNOUNCE_AFTER of 1 h, one email per person per sweep, ceilings of 6 an hour and 20 a day per person and 200 an hour for the whole installation, and it records what it will announce before any mail goes out. | read |
| `scripts/remote-test.sh` hard-codes the compose project `photonvox-test`; only the directory can be overridden. `web/scripts/screenshots.mjs` hard-codes port 5183 with `--strictPort`. **A1 uses both.** | read |

---

## 2. Key decisions, and why (where the drafts differed)

1. **Collection runs in its own `monitor` service**, the same image started with `python -m app.monitor`. It does not run in the worker.
   - A publish with its checks can take tens of seconds. Inside the worker, that would starve monitoring and turn phones "unknown" during every
     publish.
   - A hung engine could delay publishes and 911 carrier requests.
   - The worker's single-process rule stays as it is.
   - The cost is one more container, about 128 MB, which goes on Connor's deploy list.
   - A Postgres advisory lock keeps it to one collector, deploy overlaps included. The worker watches it (point 9).
2. **Cadence:**
   - `live` for each published phone system every 15 s. An instance can override this (`pbx_instance.monitor.live_every_s`, at least 10).
   - Engine-wide `status` every 30 s.
   - Call-record figures every 300 s over one connection.
   - A 60 s look at recent call records for 911 calls.
3. **The monitor reads each engine's database as `photonvox_ro` when it is sealed for that instance.** It falls back to the instance's normal
   login. This gives the monitor a separate connection budget and the least privilege it needs. It never holds more than one engine
   connection per instance.
4. **Presence depends on whether the engine pings.**
   - `pbx_instance.monitor.pinging_profiles` is set by staff once OPTIONS pinging has been checked on that engine.
   - Where the profile pings, a phone that does not answer is offline.
   - Where it does not ping, presence means "registered", the pane says that detection waits for the registration to expire, and the site rule
     widens its "together" window to match.
   - This avoids false "offline" readings for every HUEPC phone if CT 600 turns out not to ping.
5. **The unit before Step 4 is the endpoint:** each user's extension and each door station in the published document.
   - Its id is deterministic: `uuid5(phone_system:kind:doc_key)`.
   - An extension is monitored **once a fixed device has been seen on it**. After that it stays monitored, even if it stays offline for weeks.
   - An admin can set an extension to "expected" (monitored from the start) or "not monitored".
   - An extension never seen reads "no phone connected", not "offline". The demo's seed marks every demo endpoint "expected", so the conference
     room still reads offline.
   - (One draft dropped phones unseen for 7 days. That would quietly hide a phone that died. This plan does not do that.)
6. **How registrations are classified:**
   - `app`: the profile is one of the instance's app profiles (`apps`, SPIKES §2b), or the User-Agent starts with `PhotonVox-Gateway/`.
   - `door`: the extension belongs to a door station in the document.
   - `soft`: a known softphone User-Agent, such as Zoiper, Linphone, MicroSIP, Bria or Groundwire.
   - `desk`: a known desk-phone vendor.
   - `unknown`: anything else.

   **`unknown` counts as a fixed phone**, so an unrecognized model still takes part in the site rule. `app` and `soft` never make a desk phone
   look online and never prevent a site outage. The demo's `PhotonVox-demo-sim` reads as `unknown`, so it counts, with no fake vendor string
   needed. Unknown User-Agents go into the staff daily summary, so the vendor list grows from evidence.
7. **Who is told what:**
   - **Customers (through their partner) are told only what the engine itself reports:**
     - a site's phones all offline;
     - the engine reporting itself broken (a required profile down, an event-socket error, or registrations collapsing);
     - outside calling down (all of the organization's carrier gateways down, or its last 3 outbound calls failed);
     - a 911 call;
     - a rejected emergency address;
     - optionally, one phone offline for N minutes.
   - **PhotonVox being unable to reach an engine is Photon's problem:** staff are told, and customers are never told their phones are down.
   - This follows ARCHITECTURE §14, which sends "an instance or an upstream down" to the partner. One draft kept those for staff only.
8. **The email precedent is photonboard's `alerts.py`.**
   - **Hold before emailing:** a site outage is mailed after the site's confirm time, 5 min by default (1–15 per site). Engine and carrier
     problems are mailed to partners after 5 min, and to staff at once.
   - **One email per person per sweep**, covering everything that changed. Ten customers on one failed engine make one email.
   - **Recovery** is mailed after 5 min stable, and only if the start was mailed. A problem that comes back within 1 h of its recovery notice
     is not announced again.
   - **Ceilings:** 6 an hour and 20 a day per person, 200 an hour for the installation.
   - **911 is exempt from every one of these.**
   - The pane shows the problem within a minute either way. Whether GATE 5's "and sends the alert" means within that same minute is asked in
     §9.
9. **Nothing watches itself alone.**
   - The monitor writes `monitor_state.last_cycle_at`.
   - The worker emails staff "monitoring stopped" when that is more than 5 minutes old: once, then hourly.
   - While the snapshot is stale, the pane and the feed say so. Nothing opens and nothing closes.
10. **The dashboard's Phones card reads the monitor's stored state**, so the pane, the alerts and the feed always agree. Calls in progress stay a
    request-time `live` read, as today, so no calls or caller numbers are stored.
11. **vox-agent 0.3.0 (planned as 0.2.0: WP3 as built) keeps the trunk mapping out of the engine's environment.**
    - The agent only adds facts: each channel's `profile`, a three-way `ping` state on each registration, and on `status` the list of enabled
      operations, `domains_limited` and an engine-wide call count.
    - Which profiles are trunks (`htc` → the `htc` trunk) is PhotonVox's own setting, `pbx_instance.monitor.trunk_profiles`.
    - So CT 600 needs only `agent/install.sh`, with no change to its environment file.
12. **The phone level before Step 4 is honestly an extension.**
    - The web address is `phones/ext/:extension`: the extension, its devices from the engine, and their history.
    - Step 4's GDMS phones get `phones/:phoneId` and are listed on the extension page.
    - The Console feed's `phone_<id>` points stay limited to door stations until Step 4, so no point ever changes identity.
13. **A small set of operator controls** makes "never cries wolf" workable:
    - acknowledge a problem with a note ("ISP ticket 123"), which stops re-announcements;
    - snooze a site's alerts until a set time;
    - a staff-set maintenance window on an instance, which holds partner email but not staff email.

    All three are audited. They are not a rule engine.
14. **Migrations are 0015_monitor and 0016_alerts.** The numbers are provisional: chain to A1's head at merge, and a test makes sure there is
    exactly one head. The Console token needs no migration.

---

## 3. Design

### 3.1 What people see (the 3 a.m. test)

| Event | The pane (within a minute) | Partner email | Photon staff |
|---|---|---|---|
| One desk phone unplugged | Dashboard: "6 of 7 phones online · Pastor (101) offline since 3:02 a.m.: the phone, its cable or its power" | None (the per-phone alert is off by default) | None |
| A site's internet or power fails | **One** problem: "Main campus lost its connection: all 7 phones went offline at 3:02 a.m. Usually the site's internet or power." | One email after the confirm time, and one recovery email | None |
| The engine reports itself broken (profile down, event socket error, registrations collapse) | "Photon's phone engine isn't working right. Photon is on it." No site or phone problems | After 5 min (held during maintenance), one per person, listing every affected customer | At once (after 2 status reads) |
| Outside calling down (the organization's carrier gateways, or its last 3 outbound calls) | Trunk card: "Outside calls are not getting through. Photon was told at 3:04 a.m." | After 5 min | At once, for any upstream gateway down |
| PhotonVox can't reach the agent | "We can't see this phone system right now (since 3:02 a.m.)." Phones read **unknown** | **Never** | After 3 min |
| A 911 call | The Emergency card plus a problem | At once, exempt from every hold and limit | Copied |
| A FreeSWITCH restart that recovers in a few minutes (the 2026-12-11 replay) | "The phone engine restarted; phones are reconnecting." Endpoints read unknown during the grace period | None | One problem |
| The demo organization or a simulated instance | Everything shown | Never | Never |

### 3.2 Collection (`api/app/monitor/collector.py`, the `monitor` service)

- **Each instance** (role active or standby):
  - It calls `status()` through `connect_monitor()`, which has a timeout of 10 s with 5 s to connect and never uses the 310 s default.
  - Each good read writes `instance_health` and `PbxInstance.versions` (agent and FreeSWITCH).
- **Each phone system with a published version:**
  - It calls `live(domain)`. Instances are worked on one after another; the phone systems on one instance are read in turn.
  - It classifies the registrations, steps each endpoint's state machine (§3.4), and writes `endpoint_status` (and `status_event` on a
    change only).
  - It writes `system_status` with these counts: calls in progress, trunk channels per trunk, and the organization's carrier gateway states.
    Never numbers, never addresses.
- **Usage** (every 300 s, offset 150 s from the worker's drift check):
  - It works out the legacy Console figures (§3.11) over one connection per instance.
  - It computes them for each distinct timezone of the organization's sites, at most 5.
- **911 backstop** (every 60 s): outbound call records that match `dashboard.is_emergency`, of calls that ended in the last day (10 minutes until the
  December audit's review). A 911 hang-up shorter than one `live` read is still found, and so is a call made while the monitor was stopped or could
  not read the engine.
- **Problems:**
  - The pure `track()` returns what to open, keep, clear and close.
  - Its result is written in the same transaction as that phone system's snapshot.
  - Platform rows (instance or upstream) are written apart from tenant rows.
- **Expected endpoints** come from the published document through the same `dashboard.shape()` the Dashboard uses.
- **Phone providers.** A `PhoneProvider` protocol (`app/monitor/providers.py`) assembles the phone list.
  - Step 5 ships `door` (from the document) and `extension` (the engine view).
  - `desk` (Step 4, GDMS) and `app` (A1, joined on the `device=<id>` in the User-Agent) return nothing until they exist.
- **Never stored:** raw channels, caller numbers, addresses or secrets. A test feeds fixtures containing IP addresses through every snapshot
  and asserts that none survives.
- **Demo and simulated instances are collected**, so the demo pane works. Only their external mail is skipped.
- **Retention:** `status_event` older than 90 days is deleted once a day.

### 3.3 Classifying registrations (pure; `app/monitor/classify.py`)

- `classify_registration(reg, instance_monitor, doors) -> app | door | soft | desk | unknown` (decision 6).
- `parse_user_agent(ua) -> {vendor, model, firmware}`. It reads Grandstream (`GRP`, `GXP`, `WP`, `DP`, `HT`), Yealink, Poly or Polycom, Fanvil,
  Snom and Cisco SPA, plus the softphones.
- The patterns live in a data table with its own tests. The pane uses the result for its model and firmware columns.
- The phone's public address comes only from GDMS (Step 4). The agent deliberately never returns it.

### 3.4 State machines (pure; `app/monitor/rules.py`)

**What one read says about an endpoint** (`observe(regs, pinging, agent_has_ping) -> Obs`). "Fixed" devices are those classed `desk`, `door` or
`unknown`. A read gives one of these:
- `up`: a fixed device registered, and reachable where the profile pings.
- `up_unverified`: a fixed device registered on a profile that does not ping.
- `unreachable`: there are fixed registrations and none of them answers pings.
- `absent`: there is no fixed registration. The observation records whether only `app` or `soft` registrations exist.

**The endpoint** (`step(prev, obs | None, ctx, now) -> (state, events)`). Its states are `never_seen`, `working`, `working_unverified`,
`offline` (with the reason `unreachable` or `absent`), `unknown` and `removed`. Each endpoint also carries a `monitored` flag.

| From | Input | To | Rule |
|---|---|---|---|
| `never_seen` (expect auto) | `up` or `up_unverified` | `working` / `working_unverified` | One read is enough. Sets `first_seen_at`, after which the endpoint is monitored |
| `never_seen` (expect yes) | the first good read of its phone system | `offline` (absent) | Expected, never registered |
| `working`* | `unreachable` from the three-way `ping` (agent 0.3.0 and later) | `offline` | **One read**: FreeSWITCH has already retried its OPTIONS |
| `working`* | `absent`, or `unreachable` from the old true/false field | `offline` | **2 consecutive reads, at least 10 s apart**. `state_since` is the first bad read |
| `offline` | `up` or `up_unverified` | `working`* | One read. Closing the problem has its own hold (§3.7) |
| any | no fresh read for `STALE_AFTER_S`, or an engine event | `unknown` | The previous state and its `since` are remembered |
| `unknown` | a read agreeing with the remembered state | the remembered state, with its original `since` | |
| `unknown` | a read that disagrees | the normal rules | |
| any | the extension renumbered in the new published version | `never_seen` (or offline, for expect yes) | Its problem closes as "extension changed" |
| any | gone from the published document | `removed` | Its problems close as "removed" |
| any | expect set to "not monitored" | unchanged, `monitored=false` | Its problems close as "not monitored" |

\* `working` or `working_unverified`.

**Instance** (`instance_step`):
- `ok`: `status` answers and every required profile is RUNNING.
- `engine_down`: in 2 consecutive status reads, a required profile is not RUNNING or the agent reports an event-socket error. This opens a
  customer-visible `engine_down` for each organization on the instance.
- `blind`: the agent does not answer for `BLIND_AFTER_S`. This opens a staff-only `monitoring_blind`, and every endpoint on the instance becomes
  unknown.

**Engine event** (`engine_event(history, now) -> reason | None`). This keeps engine-caused drops off the sites. It holds when any of these is
true:
- this cycle's status read failed;
- a required profile is not RUNNING;
- FreeSWITCH's `uptime_s` went down, or is below `ENGINE_GRACE_S`;
- the engine-wide registration count fell by at least 50% between two status reads;
- sites of **two or more organizations** went all-offline within the same window.

While it holds, endpoints that would go offline become `unknown` ("the phone engine is reconnecting phones"), and no site or phone problem
opens. If it lasts beyond `ENGINE_GRACE_S`, it becomes `engine_down`. An instance with only one organization cannot use the comparison between
organizations, so it relies on the other tests (a documented limitation).

**Upstream gateway** (`gateway_step`, from `live.gateways`):
- It is down when its state is `FAIL_WAIT`, `FAILED` or `UNREGED`, or its status is `DOWN`, in 2 reads. These are the tests `dashboard._trunk`
  already uses.
- That opens a staff `upstream_down`.
- It also opens a customer `trunk_trouble` for each organization whose carrier gateways are **all** down, or whose last 3 outbound calls failed
  with carrier causes. When only one of two gateways is down, calls fail over and only staff are told.

### 3.5 The site rule (pure; `site_verdict(endpoints, engine_event, pinging, now)`)

`E` is the site's monitored endpoints of kind user or door, excluding `never_seen`, `removed` and app-only ones. The checks run in this order:

| Case | Site state | Problems |
|---|---|---|
| `E` is empty | `none` | none |
| An engine event holds, or any endpoint in `E` is unknown | `unknown` | none opened or closed (the engine's own problem is staff's) |
| All of `E` offline, `|E| ≥ 2`, and at least 2 went offline within the window of the latest one | **`outage`**, since the earliest of those | **One** `site_offline`. Phone problems at the site are folded into it |
| All of `E` offline and `|E| = 1` | `phone_or_site` | One `phone_offline`, worded "the phone, or the site's internet or power" |
| Some of `E` offline | `some_offline` | One `phone_offline` for each |
| Otherwise | `ok` | |

- **The window** is `SITE_WINDOW_S` (180 s) where the profile pings. Where it does not, the window is the site's longest registration expiry,
  capped at 1 h, because drops are seen only as registrations expire.
- **A phone already offline for days does not block an outage.** The rule needs the recent drops to come together, not all of them.
- **Recovery:** the outage clears when not all of `E` are offline, and closes after `RECOVER_AFTER`. Phones still offline then get their own
  problems, keeping their original `since`.

### 3.6 The phone verdict: two sources (pure; `phone_verdict(engine, gdms | None, site, instance)`)

The verdict carries `{code, tone, whose, words, action}`. Until Step 4, `gdms` is `None`. Step 4 only supplies that input.

| Instance | Engine state | GDMS | Verdict | Words |
|---|---|---|---|---|
| blind or down | any | any | `unknown` (photon) | "We can't see the phone system right now." |
| ok | `unknown` | any | `unknown` | "Live status isn't available right now." |
| ok | `never_seen` (auto) | none | `no_phone` (neutral) | "No phone has connected to this extension yet." |
| ok | `working` | none or online | `working` | "Working." |
| ok | `working_unverified` | none | `working` (info) | "Registered. This engine doesn't ping phones, so a pulled cable shows only when the registration expires." |
| ok | `offline`, site in outage | none or offline | `site_offline` (site) | "The site's internet or power is down." |
| ok | `offline` | none or offline | `offline` (phone) | "Not connected since …: the phone, its network cable or its power." |
| ok | `working` | offline | `working` (warning) | "Working. Grandstream's cloud can't reach it, so remote changes won't arrive." The engine wins: calls work |
| ok | `offline` | online or abnormal | `config_problem` (config; action re-provision) | "The phone is on but can't sign in to the phone system." |
| ok | app only | none | `app_only` | "Only the PhotonVox app is connected." Not counted as a desk phone online |
| ok | desk offline, app registered | none | `offline` | The offline words, plus "the app is still connected." |
| ok | any | unknown or stale | the engine-only row | |

- A test **enumerates every combination** of the input enums and asserts each has exactly one verdict with a valid tone and words.
- The GDMS rows are tested now with fixtures.
- Until Step 4, the pane's GDMS column reads "Not connected yet" in neutral gray, never as a failure.

### 3.7 Problems and alerts (`app/monitor/rules.py: track()`; `app/alerts.py: due()`, `recipients()`)

| Kind | Subject | Audience | Mailed |
|---|---|---|---|
| `site_offline` | `site:<id>` | partner and the pane | after the site's `confirm_min` (default 5) |
| `phone_offline` | `endpoint:<id>` | the pane; partner only if enabled | only if the site's `phone_offline_min` is set (off by default, 5–1440), optionally during the site's open hours only |
| `engine_down` | `engine:<instance>:<tenant>` | partner and staff | partners after 5 min (held during maintenance); staff at once |
| `trunk_trouble` | `trunk:<tenant>` | partner and staff | partners after 5 min; staff at once |
| `upstream_down` | `gateway:<instance>:<key>` | staff | at once |
| `engine_restarted`, `monitoring_blind`, `registrations_drop` | `instance:<id>` | staff | `monitoring_blind` after 3 min; the others at once. Simulated instances: shown only |
| `emergency_call` | `call:<a-leg uuid>` (or the call record's id) | partner and staff | **at once, exempt from every hold, ceiling, snooze and digest**; closes when the call ends. Only 911; 933 is shown with no email. Never described as a Kari's Law notification |
| `emergency_address_invalid` | `location:<id>` | partner and staff | once (`EmergencyLocation.status='rejected'`) |
| staff daily summary | none | staff | daily: unconfirmed 911 numbers (ARCHITECTURE §11a, not built until now), unknown User-Agents, failed mails |
| `fraud_breaker` | reserved | | not built (Step 2); the kind is reserved in the check constraint |

**Lifecycle:**
- A partial unique index allows **one open problem per subject**.
- A problem is **cleared** when the good state is first seen, and **closed** after `RECOVER_AFTER` (5 min) of good state. Coming back within that
  hold is the same problem.
- The recovery email is sent only if the start was mailed.
- A problem coming back within `REANNOUNCE_AFTER` (1 h) of its recovery email is not announced again.

**Recipients**, worked out at send time:
- People with an active `Access` row where `source='partner'`, the role is owner or admin, the scope covers the problem's site and `expires_at`
  has not passed. A technician limited to some sites gets only those sites.
- If there are none, the organization's own owners and admins.
- Plus up to 5 extra addresses, minus personal opt-outs.
- Staff mail goes to `OPS_ALERT_EMAIL`.
- People whose access has ended stop getting mail at once.

**Modes** (`MONITOR_ALERTS`):
- `off` (the default): mail rows are recorded as `skipped`.
- `staff`: every email goes to the staff address only. This is the shadow week in production.
- `on`.

The worker refuses to start with `on` and no Postmark token.

**Never sent externally:** nothing for `Tenant.demo` organizations or `simulated` instances. Their rows are `skipped`, with the reason shown in
the recent-alerts list.

**Sending:**
1. `track()` and `due()` decide what to send.
2. The `alert_mail` rows and the problem's `notified_at` are committed as `queued` **before** any mail goes out.
3. Each email is sent through `mail.send` and committed as `sent` at once.
4. A failure is retried with `emergency._retry`'s growing wait (at most 5 tries), then becomes `failed`, which is shown on Platform.

A stop between send and commit can resend one email at most. For alerts a duplicate is better than a loss.

For development, `MAIL_SINK=file:<dir>` writes emails to files, and `production_safe()` refuses it in production.

**Email wording:** plain sentences:
- who, which site, since when, and whose problem it is;
- what callers get meanwhile, from the site's `unreachable` setting ("calls go to voicemail");
- what to do;
- a link to the pane.

Outside numbers show their last 4 digits only.

**The dashboard's trunk card** stops saying "Photon has been told." unconditionally. It says "Photon was told at 3:04 a.m." when that is true,
and "Photon is checking" before then.

**Quiet hours:** ARCHITECTURE has none, so none are built for urgent alerts. The per-phone alert can be limited to the site's open hours (the
document's site `hours`). Connor confirms (§9).

### 3.8 Constants (`app/monitor/rules.py` and `app/alerts.py`, each named in a test)

| Constant | Value | Why |
|---|---|---|
| `LIVE_EVERY_S` / `STATUS_EVERY_S` / `USAGE_EVERY_S` / `EMERGENCY_EVERY_S` | 15 / 30 / 300 / 60 | |
| `STALE_AFTER_S` | 60 | about 4 missed reads, after which state reads unknown |
| `SITE_WINDOW_S` | 180 | "together", where the profile pings |
| `ENGINE_GRACE_S` | 300 | time for phones to re-register after a restart |
| `ENGINE_DROP_RATIO` | 0.5 | how far the engine-wide registration count must fall |
| `BLIND_AFTER_S` | 180 | before staff are told PhotonVox can't see an engine |
| `SITE_CONFIRM_MIN` | 5 (1–15 per site) | the photonboard precedent; a blip is shown, not mailed |
| `NOTIFY_AFTER` (engine, carrier) / `RECOVER_AFTER` / `REANNOUNCE_AFTER` | 5 min / 5 min / 1 h | photonboard |
| `PER_HOUR` / `PER_DAY` / `ALL_PER_HOUR` | 6 / 20 / 200 | photonboard; 911 exempt |
| `EVENT_RETENTION_DAYS` | 90 | |

**The "within a minute" budget:** the ping detection time P, plus up to 30 s for two reads (one read where the three-way `ping` reports
unreachable), plus up to 10 s for the web page's refresh. P is FreeSWITCH's ping interval plus a SIP transaction timeout of up to about 32 s
over UDP. Staging measures P (§6, S5). If the budget is missed, the ping interval is shortened or the debounce is tuned.

### 3.9 Data model

The numbers are provisional. On the branch, 0015 chains to `0010`; at merge, `down_revision` becomes A1's head. Every tenant table gets RLS in
its creating migration, following the 0009 template:
- `<t>_system` for `vox_system`;
- `<t>_team` for `vox_app` with `tenant_id IN (SELECT vx_team_tenants()) OR vx_privileged()`;
- on site tables, in addition, `AND (site_id IS NULL OR site_id IN (SELECT vx_my_sites()) OR vx_privileged())`, as a second line behind the
  routes' own site checks.

**0015_monitor**

| Table or column | Columns | Access |
|---|---|---|
| `pbx_instance` gains | `monitor` JSONB `{pinging_profiles, trunk_profiles: {profile: trunk key}, app_profiles, required_profiles, live_every_s}`; `monitor_database_url_sealed` (empty means use the normal login); `maintenance_until` | the existing policies |
| `instance_health` (PK `instance_id`) | `collected_at`, `state` ok/engine_down/blind/unknown, `state_since`, `agent_ok`, `error` (a type name, ≤ 80 characters), `agent_version`, `operations` (null on 0.1.0), `freeswitch`, `uptime_s`, `calls`, `registrations`, `profiles` `[{name, state}]`, `gateways` `[{profile, gateway, state, status, since}]` | as `pbx_instance`: staff only |
| `system_status` (PK `phone_system_id`) | `tenant_id`, `live_at`, `live_ok`, `live_error`, `active_calls`, `trunk_channels` `{trunk: n}` or null, `carrier` `{state, since}`, `usage_at`, `usage_error`, `usage` `{tz: {dayStart, monthStart, cdrCount7d, enabledExtensions, totalExtensions, concurrentCallsPeakMonth, extensions: [{extension, enabled}], trunks: [...]}}` | team, SELECT |
| `endpoint_status` (PK deterministic id) | `tenant_id`, `phone_system_id`, `site_id`, `kind` user/door, `doc_key`, `extension`, `name`, `state`, `reason`, `state_since`, `pending_state`, `pending_since`, `pending_reads`, `remembered_state`, `remembered_since`, `first_seen_at`, `last_seen_at`, `devices` `[{class, vendor, model, firmware, profile, ping, expires_s, ua}]` (never an address), `app_devices`, `monitored`, `removed_at`, `updated_at`; unique `(phone_system_id, kind, doc_key)` | team and site, SELECT |
| `endpoint_setting` (PK `endpoint_id`) | `tenant_id`, `phone_system_id`, `expect` auto/yes/no, `set_by`, `set_at` | team: SELECT, INSERT, UPDATE. Kept apart so the API never writes a row the collector owns |
| `status_event` (bigserial) | `at`, `tenant_id` (null for platform rows), `site_id`, `subject_type` endpoint/instance/gateway/site, `subject_id`, `from_state`, `to_state`, `detail`; index `(subject_type, subject_id, at desc)` | team and site; platform rows privileged only |
| `problem` | `id`, `tenant_id` (null for platform rows), `site_id`, `instance_id`, `kind` (a check constraint, §3.7), `subject` (≤ 200), `severity`, `whose` phone/site/photon/carrier/config, `audience` customer/staff, `words`, `data`, `opened_at`, `last_seen_at`, `cleared_at`, `closed_at`, `close_reason`, `notified_at`, `recovery_notified_at`, `acknowledged_at`, `acknowledged_by`, `note`; **partial unique `(kind, subject) WHERE closed_at IS NULL`** | team and site for customer rows, privileged for staff rows; `vox_app` UPDATE only on `(acknowledged_at, acknowledged_by, note)` |
| `monitor_state` (singleton) | `last_cycle_at`, `last_usage_at`, `host` | system only (added to `SYSTEM_ONLY` in `test_rls.py` on purpose) |

**0016_alerts**

| Table | Columns | Access |
|---|---|---|
| `alert_setting` (PK `tenant_id`) | `sites` `{site_id: {confirm_min, phone_offline_min, open_hours_only, snoozed_until}}`, `extra_emails` (≤ 5), `optouts` (person ids), `updated_by`, `updated_at` | team: SELECT, INSERT, UPDATE |
| `alert_mail` (the outbox and recent-alerts list) | `id`, `tenant_id` (null for staff mail), `problem_ids` uuid[], `event` start/recovery/digest, `to_person_id` or `to_address`, `status` queued/sent/skipped/failed, `reason`, `reference`, `tries`, `created_at`, `sent_at` | team, or privileged, SELECT |

**How this maps onto BUILD-GUIDE §5:**
- `phone_status` becomes `endpoint_status` plus `status_event`. Step 4's `phone` table, which is per MAC, references `endpoint_status.id` and
  holds GDMS status itself. Step 5 adds no GDMS columns.
- `alert` becomes `problem`, `alert_mail` and `alert_setting`.
- `console_token` is dropped: Step 5 uses `integration_token` with scope `vox:read`.

### 3.10 vox-agent 0.3.0 (planned as 0.2.0; backward compatible, read-only)

- **`VERSION`:** "0.3.0" (A1 P8 took 0.2.0: WP3 as built), raised with every agent change from now on (0.4.0 and 0.5.0 followed). A test
  checks that `agent/CHANGES` names the current version.
- **`/v1/status` gains:**
  - `operations`, the enabled operation names;
  - `domains_limited`, a bool (never the list);
  - `calls`, from `show calls count`, as the engine's load.
- **`/v1/live`:**
  - each registration gains `ping`: reachable, unreachable or other, from the raw `ping-status`. `reachable` is kept for older clients.
  - each channel gains `profile`, the second segment of its name, checked against `PROFILE`. It is never an address.
- **How the API uses the new fields:**
  - A leg is a trunk leg when `gateway` is true **or** its `profile` is in the instance's `monitor.trunk_profiles`. That profile also maps the
    leg to a trunk for `channelsInUse`. This fixes HTC legs on CT 600's `htc` profile, which today count as internal on Hickory's dashboard as
    well.
  - It accepts every new field being absent. On 0.1.0 agents, operations read as "unknown" and per-trunk channels are null.
- **Where it is installed:**
  - Staging, by the lead (§6).
  - CT 600, only through `agent/install.sh` with Connor's go-ahead (§9). Its `/etc/vox-agent.env` stays as it is.

### 3.11 The PhotonConsole feed (`contract/console-feed/`, written before the code)

`GET /integrations/console/v1/phone-systems?timezone=<IANA>`:
- **Auth and caching:** `Authorization: Bearer pvx_console_…`, scope `vox:read`; `Cache-Control: no-store`; cached 15 s per organization;
  throttled to 30 a minute per token.
- **Served only from snapshots.** A test asserts that `connect` is never called.
- **`timezone`** must be one of the organization's site timezones. The default is the main site's. Console passes its site's timezone, so day
  and month windows match exactly.

```json
{
  "contract": "photonvox.console-feed/v1",
  "organization": {"id": "<directory org id>", "name": "…", "consoleTenantId": "<the same id>"},
  "generatedAt": "2026-12-11T15:00:00Z",
  "sources": {
    "engine": {"state": "ok|stale|unavailable", "collectedAt": "…"},
    "usage":  {"state": "ok|stale|unavailable", "collectedAt": "…"},
    "gdms":   {"state": "not_connected", "collectedAt": null}
  },
  "phoneSystems": [{
    "id": "…", "name": "…", "status": "new|publishing|ready|failed|changed",
    "windows": {"timezone": "America/New_York", "dayStart": "…", "monthStart": "…"},
    "totals": {"cdrCount7d": 0, "enabledExtensions": 0, "totalExtensions": 0, "registeredExtensions": 0,
               "activeCalls": null, "concurrentCallsPeakMonth": 0},
    "extensions": [{"extension": "101", "siteId": "…", "kind": "user|door|other", "enabled": true,
                    "registered": true, "registrations": {"fixed": 1, "app": 0},
                    "monitored": true, "verdict": "working", "since": "…"}],
    "trunks": [{"id": "htc", "engineGatewayId": "<FusionPBX gateway uuid>", "name": "PhotonVox Trunking",
                "minutesToday": 0.0, "minutesMonth": 0.0, "minutesMonthInbound": 0.0, "minutesMonthOutbound": 0.0,
                "inboundAttribution": "dialed_number_carrier", "channelsInUse": null, "channelsPeakMonth": 0}],
    "phones": [{"id": "<32 hex>", "kind": "door", "siteId": "…", "extension": "150",
                "registered": true, "online": null, "verdict": "working", "lastSeenAt": "…"}],
    "sites": [{"id": "…", "phonesTotal": 7, "phonesOffline": 0, "outage": false}],
    "problems": [{"code": "site_offline", "severity": "error", "message": "…", "siteId": "…", "since": "…"}]
  }]
}
```

**Null means "not known", never false.** Console then writes no reading, and its stale rule fires instead of a false alarm.
- `registered` is null when the engine source is stale.
- `online` is null until Step 4.
- `activeCalls` is null when no `live` read is fresh.
- `channelsInUse` is null until agent 0.3.0 (or later) and `trunk_profiles` are in place.

**Field notes:**
- **`extensions[]`** lists every extension in `v_extensions` (the whole domain, as the legacy counts do). An extension outside the document gets
  kind `other` and a null `siteId`.
- **`registered`** follows the legacy rule exactly: true when any registration, of any class, is registered and its raw ping status is
  Reachable. `registrations` gives the counts by class so the Console mapper can apply another rule later.
- **`phones[]` holds door stations only before Step 4**, with ids equal to their endpoint ids. Step 4 adds desk phones, and A1 adds app devices,
  under their own ids.
- **`trunks[].id`** is the upstream or `own_gateways` key. `engineGatewayId` is `upstreams.gateway_uuid(instance, key)` or the
  `own_gateways` value, used for Console's one-time key map.

**The reference mapper.** `contract/console-feed/points.py` is a pure mapper from the feed to Console points, and it is the specification
Console's poller copies. Each sample has a `*.points.json` golden file.

| Console key (unchanged) | From | Semantics to copy (Console `pollers/fusionpbx.py`) |
|---|---|---|
| `ext_<slug>_registered` | `extensions[].registered` | slug = every non-alphanumeric character turned into `_`. **Legacy mode** (the default for the comparison week) emits it only where `fixed + app > 0`, exactly as today. **New mode** also emits false for monitored extensions with no registration. Connor chooses the mode at the switch (§9) |
| `registered_extension_count` | `totals.registeredExtensions` | the count of true. **Missing from ARCHITECTURE §14; kept** |
| `enabled_extension_count`, `total_extension_count` | totals | `v_extensions` with enabled='true' / all. **`total_` is missing from §14; kept** |
| `cdr_count_7d` | `totals.cdrCount7d` | **every** `v_xml_cdr` row in a rolling 7 days, with no leg filter and unanswered calls included (unlike the dashboard's `coalesce(leg,'a')='a'`) |
| `concurrent_calls_peak_month` | totals | a sweep over finished rows since the month start in `windows.timezone` (+1 at each start, −1 at each end, ends first on a tie), then the maximum with the live count |
| `active_call_count` | `totals.activeCalls` | left out when null. Production has no baseline (the old shim reports no channels) |
| `trunk_<key>_minutes_today` / `_month` / `_month_inbound` / `_month_outbound` | `trunks[]` | `round(sum(billsec)/60, 1)` with billsec > 0. **Outbound:** direction outbound, `last_app='bridge'`, `last_arg like 'sofia/gateway/<engineGatewayId>/%'`. **Inbound:** `network_addr` is withheld (GATE 1c), so direction inbound and a dialed number (`destination_number`, or `caller_destination`, normalized to 10 digits) that is one of the organization's `HeldNumber`s whose `carrier` equals the trunk key. This is identical for HUEPC, where HTC is the only carrier |
| `trunk_<key>_channels_in_use` | `channelsInUse` | left out when null |
| `trunk_<key>_channels_peak_month` | `channelsPeakMonth` | the sweep limited to trunk calls |
| new: `phone_<id>_registered`, `phone_<id>_online` | `phones[]` | only when not null; at most 49 characters |
| proposed: `site_<id>_outage`, `site_<id>_phones_offline`, `alert_count`, `alert_worst` | `sites[]`, `problems[]` | the PhotonBoard precedent, for Console's own rules |

`<key>` is Console's own trunk key (`sip`, `sip2`, …), taken from `device.config.trunk_keys[trunks[].id]`.

Photon's platform health (instances, upstreams, GDMS, the breaker) never rides on an organization's `vox:read` token. It is a later package
with its own scope, `vox:platform:read`, that only platform staff can issue (§9).

### 3.12 The pane at its four levels

Following b843308, **there is no separate Monitor page**. The customer level is the Dashboard, `monitor` still redirects there, and the
"no Monitor item" test stays.

| Level | API | Web |
|---|---|---|
| **All my customers** | `GET /monitor/customers`: one line per organization the person can reach with the view capability. Each line has the state, phones offline/total, outside calling, open problems (worst first) and the last change. Cached 30 s per person; staff views audited (`staff.viewed_monitor`); demo organizations labeled and left out of totals | `Customers.tsx` gets real columns, problems first, and keeps "Open <name>". `Platform.tsx` Organizations gets the same columns for staff |
| **A customer** (and a site) | `GET /tenants/{id}/dashboard` gains `problems[]`, `phones.offline[].since`, `phones.no_phone`, `phones.sites[].outage`, `phones.stale` and `sources {engine, gdms: not_connected}`. `/v1/summary` drops `NOT_MONITORED` when the snapshot is fresh and fills `sites[]` (down when a site outage is open; attention when some phones are offline). The schema test still passes | `Dashboard.tsx`: `<Problems>` right after `<Emergency>`, with Acknowledge and Snooze where allowed. The Phones card shows "offline since", states a site outage as one sentence, and says "N extensions without a phone". An open-problem `badge` on the Dashboard nav item. **Site home:** a small status card above `SitesPage only`, so the existing "that site alone" test holds. Making the site home the site's dashboard needs agreement (§9) |
| **A phone** (an extension, before Step 4) | `GET /tenants/{id}/phones?site=`; `GET /tenants/{id}/phones/ext/{extension}` with its devices (class, model, firmware, profile, ping, expiry), its last 50 events, its open problems and `actions[]`; `POST …/check`; `PUT …/expect` | `pages/Phones.tsx` replaces `Soon.PhonesPage`: site tabs, rows sorted by verdict, and two source columns ("Phone system: registered" and "Grandstream: not connected yet"). It keeps a slot for Step 4's "Add phones". `pages/Phone.tsx` sits at `phones/ext/:extension` |
| **Platform** (staff) | `/platform/instances` gains `health` (state, versions, operations, pinging profiles, uptime, registrations, calls), gateways with their state and since, the collector's lag, `maintenance_until` and the stock count (`HeldNumber.tenant_id is null`). `PUT /platform/instances/{id}/maintenance` | `InstancesPage` is made real, with the upstream state per instance. The GDMS tab says "Not connected yet: arrives with Step 4". The fraud breaker shows "Not built yet (Step 2)" |
| **Settings** | `GET`/`PUT /tenants/{id}/alert-settings`; `GET /tenants/{id}/alerts` (recent emails and problems); the console-token routes (§3.11) | `pages/Alerts.tsx` replaces `AlertsPage`. `pages/Console.tsx` uses a `components/TokenPanel.tsx` factored out of `Entry.tsx` |

**Phone actions.** `actions_for()` is pure and returns `{key, label, available, why}`. The web shows only what the server returns.

| Action | Before Step 4 | Capability |
|---|---|---|
| Check now: one `live` read, throttled to 6 a minute per organization. It returns what the engine says and changes no stored state | available | `vox.phone_system.view` |
| Monitor this extension: auto, expected, or not monitored (audited) | available | proposed `vox.phone_system.build` |
| Acknowledge a problem (with a note), or snooze a site's alerts (both audited) | available | proposed `vox.phone_system.build` (§9) |
| Where calls go while this phone is offline (a link to the site's `unreachable` setting) | available | `vox.phone_system.build` |
| Reboot, re-provision, factory reset | disabled: "Needs Grandstream GDMS (arrives with Step 4)" | `vox.phone.control` |
| Move to another user | disabled: "Arrives with phone enrollment (Step 4)" | `vox.phone.enroll` |
| Reboot over SIP (NOTIFY check-sync), unregister | **not offered**: it would need a new **write** operation in vox-agent on the live engine (Connor, after a security review; not Step 5) | |

**Rules for every new route:**
- It has a tenant-isolation test.
- It has a site-scope test (`require(..., sites=True)`).
- Staff viewing an organization in which they have no grant is audited.
- An answer built from snapshots never reads the engine.

**Rules for the web:**
- New types go in `web/src/api/monitor.ts` (`Trouble`, `PhoneRow`, `SiteStatus`, `CustomerLine`). `Problem` is already taken by document
  validation.
- New pages go in new files.
- Edits to shared files (`App.tsx`, `Layout.tsx`, `Soon.tsx`, `test/helpers.tsx`, `screenshots.mjs`, `app/main.py`) stay to a few lines each.

### 3.13 Hooks for later work

- **GDMS (Step 4):**
  - `phone_verdict(gdms=…)`'s rows are already tested.
  - Step 4's `phone` table references `endpoint_status.id`.
  - `sources.gdms.state` becomes `ok`, `phones[]` gains desk phones, and the disabled actions become available.
  - No shape changes, in the pane or in the feed.
- **A1 app devices:**
  - `classify` recognizes the `apps` profile and `PhotonVox-Gateway/<version> device=<id>` User-Agents.
  - App devices never count as a desk phone online and never prevent a site outage.
  - `kind: 'app'` rows render as "PhotonVox app". An unknown kind gets a generic row, tested now with a fixture.
  - Joining `device=<id>` to A1's device table is A1's follow-up, done through the `app` provider.

---

## 4. Work packages (in dependency order)

**Where the work happens:**
- A worktree `~/projects/photonvox-step5` on branch `step5-monitor`, pushed like `main`. A1 works on `main`.
- On LXC 800: the folder `/root/vox-test/s5` and the compose project `photonvox-test-s5`.
- The dev web port is recorded in DEV.md as Step 5's (not 5183).

**Every package:** small commits with no tool attribution, its tests, the docs it changes, and a BUILD-LOG note. **No package touches staging or
production.**

### WP0: isolation from A1, agreements, screenshot fixes
- `scripts/remote-test.sh` and `scripts/smoke-stack.sh` honor `VOX_TEST_PROJECT`, defaulting to today's names.
- `web/scripts/screenshots.mjs`:
  - a `SHOT_PORT` override;
  - the missing `/tenants/t1/dashboard` fixture;
  - query-aware fixture lookup (`?site=`);
  - `vox.entry.manage` added to `ALL`.
- `dashboard-shots.mjs` gains the 820×1180 size.
- Agree with the A1 builder on the points in §7 and record them in the BUILD-LOG.

**Done when:**
- `VOX_TEST_PROJECT=photonvox-test-s5 VOX_TEST_DIR=/root/vox-test/s5 scripts/remote-test.sh tests/api/test_rls.py` passes, and the default
  project is left untouched.
- `SHOT_PORT=<port> node scripts/screenshots.mjs` shoots the organization home showing the dashboard, not its error state, at 1440×900,
  820×1180 and 390×844, with no "HORIZONTAL SCROLL" line. The shots have been looked at.

### WP1: the pure core (`api/app/monitor/rules.py`, `classify.py`, `useragent.py`; no I/O)

`observe`, `step`, `instance_step`, `gateway_step`, `engine_event`, `site_verdict`, `phone_verdict`, `track`, `classify_registration`,
`parse_user_agent`, `actions_for`, and the constants.

**Tests** (`tests/unit/test_monitor_*.py`, plain rows):
- every row of §3.4–§3.6, and the exhaustive `phone_verdict` enumeration;
- timelines, each a recorded sequence of `status` and `live` answers fed through `step`:
  - a cable pull, with ping and without;
  - a site outage of 2 to 5 phones, one of them already offline for days;
  - a 60 s blip: shown, not mailed;
  - flapping: the same problem, no second email;
  - **the 2026-12-11 demo outage replayed**: one staff problem and no customer problem;
  - two organizations dropping together;
  - an app-only extension;
  - a softphone at home staying online while the desk phones drop: still an outage;
  - an unknown-model desk phone that counts;
  - a renumbered extension;
  - expectation yes, no and auto;
  - a profile that does not ping (expiry-based window);
  - an agent without `ping`;
  - GDMS present and absent.

`rules.py` and `classify.py` join `tests/check_critical.py`.

**Done when:** `cd api && ~/.venvs/photonvox/bin/python -m pytest tests/unit/test_monitor_*.py --cov=app/monitor --cov-branch` shows 100% for
both modules.

**As built (branch `s5/wp1`, reviewed again on `s5/wp1-r2`).** `rules.py`, `classify.py` and `useragent.py` are at 100% line and branch
coverage and all three are in `tests/check_critical.py`. Where the build departs from §3.4–§3.8, the code is the spec for WP4–WP7 (the
reviews of 2026-12-11 are folded in; "round 2" marks what the second one changed):
- **The engine's trouble** (round 2). The engine reports itself in trouble with 2 broken `status` reads (a required profile not RUNNING,
  or an event-socket error) with no well read between them, or by FreeSWITCH restarting again within `ENGINE_GRACE_S` of its last restart
  (a crash loop; the trouble starts at the first restart). An unanswered read neither breaks nor ends a run of broken reads. The trouble
  (`InstanceState.trouble`, `trouble_since`) lasts until the engine has read well for `ENGINE_GRACE_S` with no restart; silence does not
  end it. While it lasts:
  - staff have a platform row at once: kind `engine_down`, subject `instance:<id>`, no tenant, `since` the trouble's start. Its words follow
    the engine: "The engine reports itself broken: …" (a loop reads "FreeSWITCH restarted again within 5 minutes"), then "…and restarted;
    phones are reconnecting." or "…and reads well again; phones are reconnecting." while it settles;
  - the engine's own event (`own_event`) holds every site on the engine, with the trouble's start as its `since`;
  - the instance reads `engine_down` while its reads say broken and also while its agent is silent (not `blind`), so the pane keeps saying
    "Photon's phone engine isn't working right";
  - the per-organization rows (`engine:<instance>:<tenant>`) open once the trouble has lasted `ENGINE_GRACE_S` while the engine still reads
    broken (`engine_down`, which silence after its own word keeps, or a crash loop), and stay until the trouble is over. One well read, or one
    unanswered read while it settles, neither opens nor clears them. So a flapping engine, one that says it is broken and then goes silent
    (even inside the grace), and a crash loop all reach customers at the trouble's start + `ENGINE_GRACE_S`. Two planned restarts within
    5 minutes count as a loop too; a maintenance window (decision 13) holds the partner email.

  The plan's replay ("one staff problem, no customer problem") still holds: the hang lasted about 2 minutes before the restart that fixed it,
  and the staff row clears once the engine has read well for 5 minutes (19:21:00). A restart told on its own (`engine_restarted`) that turns
  out to be the first of a loop closes as "folded into the engine's problem". Rows no longer wanted while PhotonVox cannot see the engine
  (`blind` or `unknown`, or its latest `status` unanswered) are held as they are: no recovery email for an outage that may still be going
  on. `track()` accepts a `(kind, subject)` pair in `frozen` and in `forced` for this.
- **A restart seen while the agent was silent is part of `monitoring_blind`.** The problem's data gets `restarted_at`, and it stays open
  through the restart's grace. No separate `engine_restarted` opens.
- **An agent that answers only half** (round 2). An unanswered `status` holds the site rule for at most `STATUS_FAILED_HOLD_S` (60 s, two
  reads); after that `live` alone judges drops. After `BLIND_AFTER_S` the instance is `blind` and staff get `monitoring_blind` on
  `instance:<id>`, but a phone system whose `live` still answers is not blind: its phones are stepped from `live`, its sites are judged, and
  `phone_verdict` shows them as read (the "can't see" words only for a phone that reads unknown). The staff words then say "PhotonVox can't
  read this engine's status (…); its phones are still read." When `status` reads well but every phone system's `live` has failed for
  `ENGINE_GRACE_S` (a hung SIP profile that `sofia status` still lists as RUNNING), the per-organization `engine_down` rows open too
  (data `live_failing: true`), besides the staff `system:<id>` rows. A phone system the agent refuses (outside `VOX_AGENT_DOMAINS`) on an
  engine with no other phone system reads the same; staff hear of it first, after `BLIND_AFTER_S`.
- **PhotonVox's inferences hold only the sites taking part, each for at most `ENGINE_GRACE_S` from its own start, and never reach customers as
  the engine** (decision 7; round 2 for the per-site holds and the words). They open the staff `registrations_drop` on `instance:<id>`.
  - **A registration collapse** (the engine's count falls by half and by at least `ENGINE_DROP_MIN`, not on a restart nor a broken read)
    holds the sites taking part until `drop_at + ENGINE_GRACE_S`, when there are two or more. A site takes part when, within `SITE_WINDOW_S`
    of `drop_at` either side, every phone there that was up went offline (or read its first bad read), or at least `ENGINE_DROP_MIN` did. A
    phone unplugged at another site, a drop long before or after, and an expected extension no phone has used do not count. At one site it
    is that site losing its internet, which its own rule tells within the minute (CT 600 as any engine). Its staff row opens only within the
    hold and stays while the count has not recovered.
  - **Sites of two or more organizations going all-offline together** (`orgs_together`): each site whose outage began within
    `SITE_WINDOW_S` of another organization's is held until its own drop + `ENGINE_GRACE_S`, so a rolling series of drops (a regional ISP)
    never holds a site longer. Its staff row reads "Sites of two or more organizations went offline together: the engine, or a network they
    share."
  - Held phones read unknown with reason `held`, worded "Checking whether the site or the phone system is the cause." (never "the phone
    engine is reconnecting"). A site that does not take part is not held.
  - After the hold, each site that took part is told by its own rule in words that do not blame it: "… went offline together, at the same
    time as phones at other sites. Photon is checking whether a network they share or the phone engine is the cause." (data `cause: wide`).
    A site problem keeps the cause it opened with.
  - **Departures for the lead to confirm.** (1) `orgs_together` never becomes a customer `engine_down`, which departs from §3.4 ("if it lasts
    beyond `ENGINE_GRACE_S`, it becomes `engine_down`"): two customers on one ISP would otherwise tell every customer on the engine that it
    is broken. (2) (round 2) A registration collapse is an inference too. Decision 7 and §3.1 list "registrations collapsing" among the
    engine reporting itself broken (customers told "Photon's phone engine isn't working right", no site problems), and WP5's done-when #3
    expects `engine_down` for a collapse. As built, each affected customer gets its own site's problem in the neutral words above, after the
    hold, mailed on the site's confirm time; staff get `registrations_drop` at once. The reason: the count also falls when one customer's
    sites behind one uplink lose their internet together, where "the engine is broken" would be wrong. So an engine-side network failure
    (a bad ACL reload, the host's uplink) reaches each affected customer as site problems that do not blame the site. Decide before WP7
    mails anything.
- **A drop is judged only once a `status` read in the same cycle or later showed the engine well**, or once `status` has failed for
  `STATUS_FAILED_HOLD_S` (round 2). A failing engine shows in its phones up to `STATUS_EVERY_S` before `status` says so (2026-12-11). Until
  then the site reads `unknown`, nothing opens, and the pane says "Checking whether the site or the phone system is the cause." for a phone
  that reads offline there (round 2: never "Not connected: the phone, its network cable or its power."). It costs at most one status
  interval.
- **A phone or site that went offline at most `ENGINE_FOLD_S` (60 s) before the engine reported itself broken is the engine's.** The
  engine's own word is `event_socket`, `profile_down` or `restarted`, not an unanswered read nor an inference. Its problems close with the
  reason "folded into the engine's problem". Round 2: the phone itself reads unknown (reason `engine`) while the event holds, also when it was
  confirmed offline before `status` said so (the three-way ping needs one read). If it is still offline when the event ends, it is offline
  with `engine_drop` set: its problem says "… went offline when Photon's phone engine had trouble and has not reconnected.", a site whose
  drops all were so says "…'s phones went offline when Photon's phone engine had trouble and have not reconnected. Photon is checking."
  (data `cause: engine`), staff get `registrations_drop` ("Phones that went offline with the engine's trouble have not reconnected, at
  sites: N."), and the pane says "Not connected since Photon's phone engine had trouble." This covers phones slower than `ENGINE_GRACE_S`
  to register again after a restart, which before were told (and mailed at once) as the site's internet or power.
- **During an engine event, a site's problems clear once every phone there reads working.** They do not wait for the event to end. Nothing
  opens during an event.
- **During an engine event, only phones that would go offline read unknown, and those that went with it.** Working phones stay working, and
  phones offline before the event stay offline. Pending bad reads are kept, so a phone that did not come back goes offline as soon as the
  event ends, with the time of its first bad read.
- **The site rule** (round 2). When every phone at a site is down, the recent drops decide: two or more within the window of the latest are
  an outage (`SiteVerdict.together`, `since` the earliest of them), one alone is `phone_or_site`. A phone offline before them, an expected
  extension no phone has ever used (renumbered, or published before its phones), and one kept up only by an unrecognized device count as
  down but are not drops. So renumbering an expected site is never a site outage, and a site's last working phone dropping is
  `phone_or_site`. The outage folds only the `together` phones' problems. A phone offline before it keeps its own problem throughout (the
  same row, with its notice and acknowledgement), and the words say "N of M phones went offline together" when not all did.
  - `phone_or_site`'s problem for the phone that dropped is marked `cause: site` (others `phone`, `never` or `engine`). **For the lead or
    Connor:** §3.7 mails `phone_offline` only on the per-phone opt-in, so a one-phone site losing its internet is never mailed; WP7 can mail
    `cause: site` on the site's confirm time like `site_offline`.
  - An expected extension no phone has used reads "… is expected, but no phone has connected to it yet."
- **Unrecognized softphones** (round 2). Registrations are classed app, soft, door, desk, unknown, in that order (a softphone on a door
  station's extension is not the door station). The table gained Telephone, baresip, Blink, PhonerLite, Sipdroid, CSipSimple, Jami and
  Twinkle. An `unknown` device seen registered at the same time as a known desk phone or door station is remembered as a second device
  (`Endpoint.companions`, at most 4 User-Agents). While only such devices keep an extension up it still reads working, but the site rule
  counts it as down, so a softphone at home does not hold off the office's outage. An unknown model registered alone (a replacement desk
  phone) still counts as a phone.
- **After a site outage, phones that went offline with it and are still offline get their own problems once the site's problem has
  closed** (§3.5's "then"), not while it recovers. Their `since` is their original one. So a phone still booting is never a per-phone alert,
  and WP7 may count `phone_offline_min` from `since`.
- **A renumbered extension's problem closes as "extension changed"** even when it is expected and offline again at once. The new number's
  problem opens a cycle later with its own `since`.
- **An expected carrier gateway that the engine no longer lists is `MISSING`, which is down.** This covers an `upstreams` key, the 911
  gateway, or any system's `carrier_gateways`, absent from the engine's list (its profile stopped, or the gateway removed). It follows the
  same two-read rule and does not recover by vanishing. All must hold the names the engine lists (FusionPBX gateway uuids), or every one
  reads `MISSING`.
- **Outside calling and 911 are judged whatever the engine is doing** (round 2). `trunk_trouble` is no longer withheld during an engine
  event: gateway states come from `live`, and the call-record leg (`outbound_failing`) from the call records, neither of which a restart,
  an unanswered `status`, a crash loop or an inference makes untrustworthy. When every `live` read fails, the gateways are read from that
  cycle's `status` answer (vox-agent's `status` already lists `sofia status gateway`'s states: `StatusRead.gateways`).
  - **The 911 gateway** (`cycle(..., emergency=<pbx_instance.emergency_upstream>)`): 911 and 933 go only there, with no failover (*2026-12-23: unless a site has a second way out,
    docs/911-SECOND-WAY-OUT.md; then only the phones with no way left are told*). When it is
    down (2 reads, or `MISSING`), every organization on the instance gets a customer problem of the new kind `emergency_route_down` (subject
    `emergency:<instance>:<tenant>`, whose `carrier`): "911 calls will not go through right now: Photon's emergency carrier line is down.
    Photon is on it. Use a mobile phone for 911 until this clears." §3.7 gains this kind; WP4's check constraint lists it; **WP7 mails it at
    once to partners and staff, exempt from every hold, ceiling, snooze, digest and maintenance window, like a 911 call.**
- **A phone system whose `live` read keeps failing while the engine answers** (a domain outside `VOX_AGENT_DOMAINS`, say) opens a staff
  `monitoring_blind` with subject `system:<phone system id>` and that organization's `tenant_id`, after `BLIND_AFTER_S`. It is held while
  the instance is not `ok`. §3.7's subject list gains `system:<id>`.
- **`cycle()` owns only `CYCLE_KINDS`** (site, phone, engine, trunk, 911 route, upstream, restart, blind and drop). Any other open problem
  passed in `Snapshot.problems` (a 911 call, a rejected address, the breaker) is carried through untouched and never appears in
  `Cycle.tracked`. Their own code paths call `track()` for them.
- **`EngineEvent` reasons:** `status_failed` (unanswered), `event_socket`, `profile_down`, `restarted`, `registrations_drop` and
  `orgs_together`. `own_event()` gives the first four for every site on the engine (`Cycle.engine`); `infer()` gives the two inferences for
  the sites taking part (`Cycle.held`). §3.4's single `engine_event()` is gone.
- **`cycle()` composes everything for one instance and one round of reads.** WP5's collector calls it and does only the I/O. The pure core
  also has these:
  - `expected_endpoints()`, which reads `doc.users` and `doc.doors`, because `dashboard.shape()` drops the document keys the ids need;
  - `endpoint_id()`, with a fixed namespace;
  - `StatusRead.from_answer()`, `Snapshot`, `System` and `LiveRead`.
- **WP5 must:**
  - stamp every read of a cycle (`StatusRead.at`, `LiveRead.at`) with that cycle's `now`, as the tests do. "A status read in the same cycle
    or later" depends on it;
  - read `status` on its first cycle, since sites read `unknown` until a status read has shown the engine well;
  - read `pbx_instance.monitor.live_every_s` through `MonitorSettings`, which keeps it between 10 and 30 s. Slower would turn every phone
    unknown between reads, because `STALE_AFTER_S` is 60;
  - pass the instance's emergency gateway (`pbx_instance.emergency_upstream`) as `emergency`.
- **WP3 must** (round 2) make vox-agent 0.3.0's event-socket wait (`esl_api`'s 30 s) shorter than the monitor's 10 s read, so a hung engine
  answers with an event-socket error rather than silence. The rules no longer depend on it (silence after the engine's own word is the
  trouble going on), but an answer reaches customers sooner and with the right words when the hang starts with silence.
- **What WP4 must store** (the next cycle needs it, so a collector restart, a deploy or the advisory-lock handover must not lose it). §3.9's
  columns hold only part of it. The simplest home is a JSONB `rules_state` column on `instance_health` (the whole `InstanceState` and the
  `GatewayState`s) and on `system_status` (that system's `live_at` and `live_failing`):
  - `Problem.since`: the trouble's own start, which can be earlier than `opened_at`;
  - `Endpoint.pinged`, `Endpoint.expires_s` (the longest registration expiry seen, which sets the window where nothing pings),
    `Endpoint.companions` and `Endpoint.engine_drop` (the other `Endpoint` fields are §3.9's `endpoint_status` columns);
  - `InstanceState`: `last` (the latest read: `at`, `answered`, `error`), `last_answer_at`, `fail_since`, `bad_reads`, `bad_since`, `why`,
    `uptime_s`, `registrations`, `restarted_at`, `restart_folded`, `drop_at`, `drop_from`, `trouble`, `trouble_since`, `looping`;
  - `GatewayState`: `down`, `bad_reads`, `bad_since`, `since` (§3.9's `gateways` shape has only `since`);
  - `Snapshot.sites` (each site's last state, so a site's `status_event` is written on a change only), `live_at` and `live_failing`.

  Rebuilt from nothing, the cost is this. A broken engine is debounced again and a trouble in progress starts again (open problems keep
  their own `since`, and customer rows already open stay while it is broken). A restart already folded into the trouble or `blind` opens a
  separate `engine_restarted`. A registration-drop hold is lost. Every site writes one `status_event`. Sites read `unknown` until the
  first status read. Site, phone and `engine_down` problems already open are held until a status read shows the engine clear. Gateway and
  blindness problems may read cleared for a few reads before they come back within their hold. That closes nothing, so no recovery is
  mailed by mistake.
- **The alert constants** (`NOTIFY_AFTER`, `REANNOUNCE_AFTER`, the ceilings, the setting ranges) are in `rules.py`. WP7 imports them.
- **WP7 must also know:**
  - `emergency_call` has no hold. Its own path calls `track()`, and the problem closes on the first call that no longer wants it, so a 911
    problem can open and close at once and must still be mailed.
  - `emergency_route_down` is mailed at once, exempt from everything (above).
  - A problem folded into a site's or the engine's problem closes with the reason "folded into the site's problem" or "folded into the
    engine's problem", not "recovered". It gets no recovery email.
  - A site problem's data carries `phones`, `together` and `cause` (`site`, `wide` or `engine`); a phone problem's carries `extension` and
    `cause` (`phone`, `site`, `never` or `engine`).
- **Phone actions:** acknowledge is offered on the phone page, and snooze stays a site action. A door station has no "where calls go" and no
  "move". An action the person lacks the capability for is left out.
- **What is stored of a User-Agent** (`classify.scrub`) has every IPv4 or IPv6 address and every MAC (colon, dash or 12 bare hex digits)
  blanked, whatever letters or "_" are next to it (a fifth number makes it a version). Where the text reaches vox-agent's 80-character
  cut, whatever the cut left of an address at the end is blanked too. An IP-shaped firmware is kept only for Grandstream, Yealink and Snom,
  whose firmware has that shape. vox-agent passes the User-Agent through as the phone sent it, so this is the only guard.
- **The replay fixture** is `api/tests/unit/fixtures/demo-outage-2026-12-11.json`. No monitor ran that day, so it is reconstructed, in two
  readings of the hang: the profile missing, and the agent silent. A second test replays the hang at every alignment of `status` and `live`
  (6 status phases, 3 hang offsets), for agent 0.1.0 and for 0.3.0's three-way ping, and checks that the pane blames no phone at any cycle.
- **Review round 2's timelines** (`test_monitor_timelines.py`, the end of the file) replay each finding: `status` alternating between
  broken and unanswered; broken then silent (inside the grace too); a flapping engine; a crash loop; every `live` failing while `status`
  answers, and the reverse; phones slower than the grace after a restart; rolling drops of six organizations; an inference beside an
  unrelated unplugged phone; one unplugged phone beside a site's outage; a collapse long past; a site's last phone; a long-offline phone
  through two blips; an unrecognized softphone at home; renumbering an expected site; a cable pull read every 10 s; the 911 gateway down
  (also seen by `status` alone, and missing). The boundaries `CONFIRM_GAP_S`, `SITE_WINDOW_S`, the collapse threshold and the fold window
  each have a row at their exact value.

### WP2: the Console feed contract (contract first, BUILD-GUIDE §4 item 4)
- `contract/console-feed/schema.json`.
- Samples, all fictional:
  - `small-office.sample.json`;
  - `engine-unavailable.sample.json`;
  - `with-door.sample.json`;
  - `two-timezones.sample.json`.
- `points.py`, with legacy and new modes, and the `*.points.json` golden files.
- A `README.md` holding the mapping table of §3.11.

**Done when:** `tests/unit/test_console_feed_contract.py` validates every sample and maps each one to exactly its golden key set and values. The
cases include `cdr_count_7d` without a leg filter, inbound minutes by carrier, nulls left out, and both modes of `ext_*`.

### WP3: the agent, the monitoring client, the simulator
- **vox-agent 0.3.0** (§3.10; planned as 0.2.0) with tests:
  - `ping-status` values;
  - channel names on `internal`, `htc`, `external` and `loopback`;
  - **no answer carries an IP-shaped string**;
  - its event-socket wait shorter than the monitor's 10 s read, so a hung engine answers with an event-socket error (WP1 as built, round 2);
  - the version and `CHANGES` check.
- **API:**
  - `status()` joins the `Agent` Protocol; `NoAgent.status()` raises `NoAgentError`, which reads "no agent" on Platform.
  - `service.connect_monitor(instance)` uses `monitor_database_url_sealed` when set, NullPool, the short agent timeouts and one connection per
    instance (a semaphore), with `dispose()` in a `finally`.
  - `manage set-monitor <instance> pinging=… trunk=htc:htc app=apps live-every=15`.
  - `manage set-monitor-db <instance>`, which prompts for the URL, seals it and never prints it.
- **Simulator:** the answering SIPp replies 200 to OPTIONS, so demo phones stay reachable once staging pings. Optional:
  `scripts/demo-sim.sh cut <extension|site>` and `restore`, done inside the simulator with no host firewall.

**Done when:**
- `cd agent && ~/.venvs/photonvox/bin/python -m pytest tests -q` passes.
- `pytest tests/unit/test_engine_agent.py` passes, including an `httpx.MockTransport` that never answers and fails the monitoring call within
  11 s.
- `pytest sim/tests -q` passes, including OPTIONS.

**As built (branch `s5/wp3`).** Where the build departs from §3.10 and the list above, the code is the spec for WP4–WP8:
- **The agent is 0.3.0, not 0.2.0.** A1 P8 reached main first and took 0.2.0 (A1-PLAN §12.4: "whichever merges second takes 0.3.0").
  WP11 changed this plan's references (§0, decision 11, §3.4, §3.10, §3.11, §6 S4 and S10, §9 item 4, §10, WP1's notes) and the
  comments in `rules.py` and `classify.py` to say 0.3.0 or later: 0.4.0 (engine/domain-add) and 0.5.0 (A1 P11) followed, each carrying
  0.3.0's facts, and staging runs 0.5.0 since GATE A1. The rules look for the fields, never at the version, so nothing else changes. `contract/console-feed` (README and `schema.json`'s `channelsInUse`) says 0.3.0 (review round 1). `agent/CHANGES` records it;
  installed nowhere.
- **What 0.3.0 adds** (every older field is still sent, with its meaning; no operation, setting or environment line is added):
  - `status`: `operations` (the names the engine allows the API, sorted), `domains_limited` (a bool, never the list) and `calls`
    (`show calls count`). `status` now runs its commands over one event socket connection.
  - `live`: each registration's `ping` is `reachable`, `unreachable` or `other` (anything else, or no ping-status at all). Registrations
    already carried `profile`. A profile that does not ping still reads "Reachable", which is why `pinging_profiles` decides what it means.
  - `live`: each channel's `profile` is the second part of its name when it is shaped like a profile's name (vox-agent's `PROFILE`, so never
    an address). It is null for `loopback/…`, for FreeSWITCH's dial form `sofia/gateway/…` and for anything else. `gateway` is unchanged, so
    an HTC leg on CT 600's `htc` profile still reads `gateway: false` with `profile: "htc"`. WP5 and WP6 treat a leg as a trunk leg when
    `gateway` is true or its `profile` is in `trunk_profiles` (§3.10).
  - **`status` and `live` take `READ_WITHIN_S` (7 s) at most in all**, from the event socket's connect to the last answer (review round 1;
    this is the "WP3 must (round 2)" of WP1's as-built notes). A FreeSWITCH that stops answering is a 500 `TimeoutError`, the engine's own
    failure, within the monitor's 10 s read, where before each answer was waited for 30 s and the monitor read silence (`AgentTimeout`).
    Publishing's operations keep 30 s for each answer (`ESL_WAIT_S`). vox-gateway's `live` is held to the same 7 s.
  - A User-Agent is still passed on as the phone sent it, so `classify.scrub` stays the only guard on what is stored. The agent's
    "no answer carries an IP-shaped string" test therefore checks every field except `registrations[].agent`. Grandstream's and Yealink's
    firmware is IP-shaped, so that field cannot be held to it.
- **The monitoring client** (`app/engine/agent.py`):
  - `Agent` gains `status()`. `ReadAgent` (`status`, `live`) is what the monitor gets.
  - `MonitorAgent` reads `status` and `live` only, and has no method that writes. Each read runs on a thread of its own and is waited for
    10 s at most (`MONITOR_TIMEOUT_S`; httpx gets 10 s per read and 5 s to connect). httpx's timeouts bound one step of a request, not the
    whole of it, and a transport that never returns ignores them, which the done-when test proves. A read given up on keeps its thread
    until httpx ends it. While two such reads are still running for one agent (`MONITOR_WAITING_MAX`), the next read fails at once. Reads
    within their deadline are not limited.
  - Errors are `AgentTimeout` (an `AgentError`) and `AgentError` with `code` (the HTTP status) and `reason` (the agent's `error`, "" when
    the answer is not vox-agent's own JSON). A 200 whose body is not JSON, or not a JSON object, is an `AgentError` with code 200.
    `NoAgentError` is a `RuntimeError`: `NoAgent` raises it for every operation, `status` and `live` included.
  - **For WP5's `StatusRead`:** `agent.engine_failure(e)` gives the failure's kind when the error is vox-agent's own 500 (`{"error":
    <kind>}`, e.g. `ConnectionError` or `TimeoutError` from the event socket), and None otherwise. Only then is the read answered:
    `StatusRead.failed(at, engine_failure(e), answered=True)`. A 500 that is not the agent's own (a proxy's page, an empty body; `reason`
    "") says nothing about the engine, so it is unanswered, as review round 1 found the earlier "`code == 500` is answered" would have
    made it a customer-visible `engine_down`. Everything else is unanswered too, with the exception's type name as the error:
    `AgentTimeout`, httpx's `ConnectError`/`ConnectTimeout`, 401, 404 (an operation the engine does not allow), a 200 that is not a JSON
    object, and `NoAgentError`.
- **`service.connect_monitor(instance)` is a context manager:** `with connect_monitor(i) as (eng, agent): …`.
  - It uses `monitor_database_url_sealed` when that is set and not empty, else the instance's login. (It read the column with `getattr`
    until WP4 added it.)
  - The connection (`MONITOR_DB_ARGS`): NullPool, 5 s to connect, `lock_timeout=5s`, `statement_timeout=10s` of its own whatever the
    role sets (`MONITOR_DB_STATEMENT_S`), `client_connection_check_interval=2s` (the engine ends a query whose client has gone),
    `default_transaction_read_only=on` (a write fails), `application_name=photonvox-monitor` (visible in the engine's `pg_stat_activity`),
    and libpq's keepalives (5 s idle, 2 s apart, 2 probes) and `tcp_user_timeout` of 10 s, so a link that drops ends a wait in about
    10 s, not TCP's 15 minutes or 2 hours. Every option is in PostgreSQL 14 and later (the engines run 18).
  - **Each connection is cut `MONITOR_DB_HOLD_S` (15 s) after it opened** if it is still open (review round 1): its socket is shut down,
    so libpq's wait for a database that went silent ends at once with the driver's `OperationalError` ("server closed the connection
    unexpectedly"), and the monitor logs which instance's database it cut. Neither a statement timeout nor keepalives can end that wait
    when the engine's backend hangs or the link keeps acknowledging. With NullPool a connection is one `with eng.connect()` block, so
    **WP5 must keep each block to a few short reads, and never read the agent inside one.** A cut query's backend runs on until the engine
    notices (about 2 s, `client_connection_check_interval`), so for that moment the engine may see two of the monitor's connections.
  - **One engine connection per instance in the process** (`one_connection`): a database connection opens only once the instance's slot is
    free, and gives it back once however it closes. A slot not free within 5 s is `EngineBusy`. This holds however many engines are made
    for one instance (a cycle, the 911 look, Check now). A refused login gives the slot back, and so does a connection stranded when a
    connect event fails after it opened (the dialect's first-connect initialize, if the backend is terminated or the link drops during
    its first queries). SQLAlchemy closes that one without the pool's `close` event, so the slot is given back from the dialect's
    `do_close`/`do_terminate`, which every close passes through; before review round 1 it stayed taken until the process restarted.
  - The engine is disposed however the block ends. The agent is a `MonitorAgent`, or `NoAgent`.
- **`service.probe_monitor_login(url)`** connects the same way (`MONITOR_DB_ARGS`, cut after `MONITOR_DB_HOLD_S`) and reads
  `v_extensions` and `v_xml_cdr`, or raises.
- **`manage set-monitor <instance> [pinging=…] [trunk=<profile>:<key>,…] [app=…] [required=…] [live-every=…]`:**
  - A setting given replaces that setting whole, and a setting not given is kept. `pinging=`, `trunk=` and `app=` empty one.
  - With no setting, it shows the current values.
  - It is strict where `MonitorSettings.from_json` is lenient: a profile name must match vox-agent's pattern; a trunk key must be one of the
    instance's upstream keys or `own_gateways` keys; `live-every` must be 10–30; `required=` may not be empty; no key may be given twice.
    A typo is refused, never stored as nothing.
  - Audited as `instance.monitor_set`.
- **`manage set-monitor-db <instance>`** reads the URL from standard input; typed at a terminal, it is not echoed. It proves the URL with
  `probe_monitor_login` and seals it. A failure is told by its kind only, so the URL is never shown. The audit row
  (`instance.monitor_login`) holds the login's user name, never the URL. `set-monitor-db <instance> off` goes back to the instance's login.
- **Both commands refused until migration 0015** ("comes with migration 0015 … nothing was changed"). WP4 added the columns, removed the
  guard and its two refusal tests, and `tests/api/test_monitor_connect.py::test_the_operators_commands_store_and_audit` runs.
- **The simulator** answers SIP OPTIONS on both answering ports (5200 for the phones, 5071 for the carrier) with 200 OK. Each ping's
  dialog is kept 4 s, so a retransmitted ping is answered again. INVITEs go exactly as before. The image is `photonvox-demo-sim:2`. S2's
  way back is `sim/` as it was before WP3's merge and `demo-sim.sh up`, which always builds, so it makes `:1` again (in seconds: the images
  share all but their last, small layer). `demo-sim.sh remove` removes both. SIPp is not on the runner, so `sim/tests/test_options.py`
  walks the scenario the way SIPp 3.6.1 does. S2 proves it against the engine.
- **Not built:** the optional `scripts/demo-sim.sh cut|restore`. It would change the live demo (production's demo pane reads staging) and
  could be checked only on LXC 800 and CT 610, which this package does not touch. S5/S6 pause their own per-phone SIPp containers instead.
- **Tests on LXC 800** ran as `VOX_TEST_PROJECT=photonvox-test-wp3`, `VOX_TEST_DIR=/root/vox-test/wp3`. `remote-test.sh` accepts one suffix
  after `photonvox-test-` (`^photonvox-test(-[a-z0-9]+)?$`), so a name like `photonvox-test-s5-wp3` is refused.

### WP4: migration 0015, models, RLS
- The tables of §3.9 (0015 part), the SQLAlchemy models and the deterministic endpoint id helper.
- `tests/api/test_migrations.py`: one head; numbering contiguous.
- `test_rls.py`:
  - the new tables appear in the schema checks;
  - a tenant-B person sees none of A's rows;
  - a person limited to some sites sees only those sites;
  - platform rows are privileged only;
  - `monitor_state` is added to `SYSTEM_ONLY` on purpose.

**Done when:** `VOX_TEST_PROJECT=photonvox-test-s5 … scripts/remote-test.sh tests/api/test_rls.py tests/api/test_migrations.py
tests/api/test_monitor_models.py` passes, and upgrade, downgrade to 0010 and upgrade again succeed.

**As built (branch `s5/wp4`).** Where the build departs from §3.9 and the list above, the code is the spec for WP5–WP10:
- **The chain.** `0015_monitor.py` follows `0011`, A1's head on `main` (A1 holds 0012–0014, Step 5 0015–0016, a Step 4 session 0017).
  The numbers are reserved, not an order. **A migration merged later chains after the head it finds, even when its number is lower**
  (A1's 0012 merged after 0015 follows 0015), and **a migration already merged or deployed is never chained again**: wherever it has run,
  alembic would take the ones moved in front of it as applied and skip them. So "numbering contiguous" becomes: `test_migrations.py`
  checks one head, each revision's `down_revision` the one before it, each file named after its revision, and every number up to the
  highest either in the chain or in `HELD_ELSEWHERE` (0012–0014, 0016, 0017), in any order. A number taken twice is two heads. A test runs
  the check on a copy of the scripts with a held number chained after the head, and `MERGED` pins what each revision on `main` follows
  (0002–0011; a merge adds its own line). The downgrade test undoes 0015 and everything after it in the chain (to 0015's `down_revision`,
  0011 here), and 0011 and everything after it (to 0010), in chain order, not by number. Each leaves exactly the older schema, and
  `upgrade head` brings back the same tables, columns, constraints, indexes, functions, grants and policies.
  **At the merge into `main` (with WP5):** Step 4's 0017 had merged first (after 0011), so 0015 follows 0017: the chain is
  0011 → 0017 → 0015. `HELD_ELSEWHERE` is 0012–0014 and 0016, `MERGED` gains 0017 after 0011 and 0015 after 0017, Step 4's own one-head
  test is folded into the chain check, and the downgrade test also undoes 0017 (and 0015 after it) to 0011.
- **What the next cycle needs is stored** (WP1's "What WP4 must store"). The shape is `app/monitor/store.py`'s, a new pure module that
  joins the critical modules:
  - `instance_health.rules_state` = {`instance`: the whole InstanceState with its latest StatusRead, `gateways`: {name: GatewayState},
    `sites`: {site id: state}};
  - `system_status.rules_state` = {`live_at`: the last good `live` read, `live_failing`: [the first failed read of the run, the latest
    error]}. The column `live_at` is the latest read, good or not;
  - `endpoint_status` has one column per `Endpoint` field, so it gains `pinged`, `expires_s`, `companions` and `engine_drop`. `devices`
    keeps §3.9's keys plus `reachable` (vox-agent 0.1.0's flag, which `observe` reads) and, for an app, `device`;
  - `problem` gains `since` (the trouble's own start);
  - `instance_health.gateways` gains `down` (the rules' verdict after two reads) beside §3.9's keys.

  **Proof.** Every timeline in `test_monitor_timelines.py` runs twice: as written, and with the monitor restarted before every cycle (its
  snapshot stored and loaded through JSON). Restarted, each cycle checks that the snapshot loaded equals the one the running monitor
  holds (but for an endpoint already removed, which `load` leaves out), and that the cycle run from it gives the same result (snapshot,
  events, problems, verdicts) as the cycle run from the one kept. A load that drops any one piece fails timelines; checked for each
  site's state, a gateway's verdict, an endpoint's `pinged` and the instance's `last_answer_at`, which the timelines' own assertions
  alone did not catch. `test_monitor_models.py` stores a snapshot with every field set through the models in Postgres, and it comes back
  equal.
- **For WP5** (`store`'s functions):
  - `load(instance id, instance_health.rules_state or None, the instance's system_status rows, its endpoint_status rows, its open problem
    rows)` gives the Snapshot. Rows may be model instances or mappings. An endpoint already `removed` is left out, as the running rules
    drop it the cycle after. A `rules_state` that cannot be read (`{}`, another instance's, a time with no offset, a field missing, a
    list too short) starts the instance again from nothing, which closes nothing;
  - write `health_columns(snap, now)`, `system_state(snap, id)` for each of `systems_of(snap)`, `endpoint_columns(e)` and
    `event_columns(ev)`. `health_columns` sets the engine's reported facts (versions, operations, calls, profiles) only from an answer
    that carried them, so a failed read keeps the last ones. An event's detail is cut to 300 characters;
  - **problems have more than one writer.** The rules own `store.PROBLEM_RULES` (words, data, site, since, last seen, cleared, closed,
    close reason). The notices (`notified_at`, `recovery_notified_at`) are WP7's, written as the system, and the acknowledgement
    (`acknowledged_at`, `acknowledged_by`, `note`) is the API's (0015's column-level grant). The rules carry those five unchanged, and a
    snapshot's copy of them is only as fresh as its load. So the monitor writes only `Cycle.tracked`, and only what it owns: first
    `c = store.with_problem_ids(c)`, which names each problem `track` has just opened (the same id in `tracked.opened` and in the next
    snapshot, so a monitor that keeps its snapshot updates that row next cycle instead of inserting it again); then an INSERT of
    `problem_columns(p)` for each of `tracked.opened`; then `session.execute(update(MonitorProblem), [problem_updates(p) for p in kept +
    cleared + closed])` (SQLAlchemy's bulk UPDATE by primary key, the id and `PROBLEM_RULES` only). Never write a whole loaded problem
    back: an admin's acknowledgement made meanwhile would vanish within a cycle (decision 13's "stops re-announcements" with it), and a
    notice recorded meanwhile would go back to null, so WP7 would announce the problem again. Anything that decides on the notices or the
    acknowledgement (WP7's `due()`, the pane) reads the rows, not a snapshot. Problems outside `CYCLE_KINDS` (911, a rejected address)
    are not the cycle's to write. A closed problem is not loaded again;
  - **expectations are read by phone system and endpoint id together**, never by endpoint id alone (WP5 and WP8 both):
    `System.expects = store.expects_of(phone_system id, endpoint_setting rows)`, and WP8's routes read and write `where phone_system_id
    = <the endpoint's phone system> and endpoint_id = ...`. Staff may write a row for any endpoint id under a phone system; read by the id
    alone, one written under another phone system could set this one's endpoint to "no", which closes its problems as not monitored;
  - `status_event` has no instance column. A gateway's event has the gateway's name as `subject_id` and no organization, as `rules.Event`
    gives it.
- **Row-level security** is as §3.9 says, with these additions, each tested in `test_rls.py`:
  - `problem`: the app role's UPDATE is column-level (`acknowledged_at`, `acknowledged_by`, `note`). It reaches only open rows the person
    can read (a closed problem is history, for staff too), and its WITH CHECK takes an acknowledgement only in the person's own name, or
    none at all (all three null: withdrawn). So nobody acknowledges anonymously or in another's name, and no note stands without an
    acknowledgement; the check constraint `ck_problem_acknowledged` holds the same for every writer. Anyone who may acknowledge a problem
    may take the acknowledgement over or withdraw it, as themselves: a policy cannot see the old value, so WP7's acknowledge route audits
    which.
  - `endpoint_setting` is keyed by `(phone_system_id, endpoint_id)`, not `endpoint_id` alone. With the id alone, an admin of one
    organization who knew another's phone system id could take that organization's endpoint id first, and its admins could then never
    set it. An insert needs the phone system to be the organization's own (`EXISTS` on `phone_system`, read through its own policy) and
    `set_by` to be the person. Updates are column-level (`expect`, `set_by`, `set_at`), as the person. There is no DELETE.
  - **`endpoint_setting` has a site line** (2026-12-12 review): SELECT, INSERT and UPDATE reach only an endpoint the monitor has listed
    under that phone system at one of the person's sites. The SECURITY DEFINER helper `vx_my_endpoint(phone_system_id, endpoint_id)`
    reads `endpoint_status` on the policy's behalf, as `vx_my_sites()` reads `access`, and answers only yes or no. It reads the endpoint's
    site as the monitor last wrote it, so nothing goes stale when a user moves. An endpoint the monitor has not listed yet (it lists every
    endpoint of a published document within one cycle) is staff's only. Without the line, an admin limited to one site could set a phone
    at another site to "no" and close its problems. WP8's routes still check the endpoint's site first.
  - Platform rows of `status_event` (no organization) and staff rows of `problem` (audience staff, with or without an organization) are
    privileged only. `monitor_state` has no grant at all (`SYSTEM_ONLY`); the Platform pane's collector lag (WP9) reads it as the system.
  - A plain `user` sees none of it: the pane is the admins' and owners' (§3.12's NotForYou).
- **Checks beyond §3.9.** Every state, reason, kind, audience, whose, severity, expectation and event subject is held to the rules' own
  tuples, which `rules.py` defines (`REASONS` = `OFFLINE_REASONS` + `UNKNOWN_REASONS`, `SUBJECT_TYPES` and `SEVERITIES` were added for
  this): the models import them, the migration lists them, `test_monitor_models.py` holds the two equal, and every cycle of every
  timeline in `test_monitor_timelines.py` is checked to write only those values (and a stored problem to change only in
  `PROBLEM_RULES`). A reason or subject the rules start writing without adding it there fails the timelines, not the database. The kinds
  include `emergency_route_down` and the reserved `fraud_breaker`. A customer row must have an organization, a closed row must have been
  cleared, an acknowledgement must say who, and `monitor_state` is one row.
- **The model for `problem` is `MonitorProblem`.** `Problem` is taken by `rules.Problem` and `document.validate.Problem`.
- **The endpoint id helper is WP1's `rules.endpoint_id`.** A test pins two of its values, so its namespace can never change.
- **`manage set-monitor` and `set-monitor-db` store now.** The "comes with migration 0015" guard and its two refusal tests are gone, and
  `connect_monitor` reads the column directly.
- **Tests on LXC 800** ran as `VOX_TEST_PROJECT=photonvox-test-wp4`, `VOX_TEST_DIR=/root/vox-test/wp4`: the done-when files with
  `test_monitor_connect.py` (64 passed), and the full suite with `COVERAGE=1` (1878 passed, 7 skipped; every critical module at 100%,
  `store.py` included; 99% in all, the lines missed being outside this package). The API unit tests pass on the runner as well, and
  `tests/unit/test_monitor_*.py` keeps `app/monitor` at 100% line and branch coverage. (After the 2026-12-12 review; before it, 57 and
  1866.)

### WP5: the collector and the usage figures
- `api/app/monitor/collector.py` and `__main__.py` (§3.2), `providers.py`, and `usage.py`, whose SQL follows the legacy semantics of §3.11
  exactly.
- A compose service `monitor`:
  - 128 MB, with the worker's hardening and environment;
  - its own heartbeat file, with a healthcheck that fails after 120 s;
  - the advisory lock.
- `scripts/deploy.sh` and `rehearse-deploy.sh` know about it.
- **Worker:** the "monitoring stopped" watchdog, a one-minute check.

**Done when** `tests/api/test_monitor_collector.py` and `test_monitor_usage_sql.py` pass on LXC 800. They use a scripted fake agent, a fake
clock and the `fpbx_test` schema extended with the `v_xml_cdr` columns needed, and they prove:
1. A cable pull opens one phone problem at the expected read.
2. Three phones dropping together give one `site_offline` problem and no phone problems.
3. An engine collapse gives `engine_down` and no site problems.
4. A silent agent makes everything unknown, opens only `monitoring_blind`, and opens no customer problem.
5. One failing engine does not stop the others from being collected.
6. One failing `live` read turns only that phone system unknown.
7. A second collector is refused by the lock.
8. At most one engine connection is held per instance.
9. No snapshot contains an IP-shaped string from the fixtures.
10. Stale data reads unknown.
11. Demo and simulated instances are collected.
12. The golden usage values (worked out by hand from Console's query text) match.
13. The watchdog sends its email.

Also, `scripts/smoke-stack.sh` with the project override shows `monitor` healthy beside the worker.

**As built (branch `s5/wp5`, on `s5/wp4`).** Where the build departs from §3.2, §3.7 and the list above, the code is the spec for WP6–WP10:
- **The service.** `python -m app.monitor` (`app/monitor/__main__.py`, `collector.main`) is the compose service `monitor`: the API's image,
  the worker's environment, logins and hardening (read-only root, `/tmp` on tmpfs, no capabilities, no new privileges), 128 MB in both
  compose files. It writes `/tmp/monitor.ok` (`MONITOR_HEARTBEAT_FILE`) on every turn of its loop; its healthcheck fails once that is 120 s
  old. It refuses an unsafe production configuration, as the worker does. **`docker-compose.dev-lxc.yml` turns it off** (profile `off`, as
  the worker): on the dev stack it would read the staging engine; S5 turns it on for its own organization.
- **One monitor at a time** (`collector.Lock`): `pg_try_advisory_lock(LOCK_KEY)` on PhotonVox's own database, on a connection of its own
  in autocommit, held for the life of the process. A monitor without it stands by, tries again every 10 s and says so once a minute
  (`collector.step`). A lost connection is noticed on the next turn, and the lock taken again if it is still free.
- **The round.** For each instance whose role is `active` or `standby` (not `draining`), one after another: `live` for every published
  phone system every `MonitorSettings.live_every_s`, `status` every 30 s, both on the first round (a fresh process reads everything at
  once), the call records every 60 s and the usage figures every 300 s, each due within 1 s of slack. A round loads what the rules carried
  from the database every time (`store.load`: `instance_health.rules_state`, the instance's `system_status`, `endpoint_status` and open
  `problem` rows), rather than keeping it in memory: the database is always what the next round starts from, and WP4's restart equivalence
  makes that the same as keeping it. It reads the agent first and the engine's database after (never the agent inside a connection), runs
  `rules.cycle` with every read stamped with the round's time, passes `pbx_instance.emergency_upstream` as the gateway id it names
  (`upstreams.gateway_uuid` or `own_gateways`), and writes in **one transaction**: `instance_health` (`store.health_columns`), each phone
  system's `system_status`, every endpoint of the snapshot (one upsert), the events, the problems as WP4 says (updates of the rules'
  columns first, then the inserts, with `store.with_problem_ids`), the 911 problems, and `pbx_instance.versions` (`agent`, `freeswitch`,
  merged into what is there) on a well `status` read that changed them. "Platform rows apart from tenant rows" is read as their scoping
  (no organization, staff audience), not separate transactions.
- **A failing engine's round stops early** (review of WP5). Instances wait their turn, and an engine that fails slowly (its host or the
  mgmtnet overlay down, so every connect times out; or a hung FreeSWITCH, whose agent answers its own 500 after 7 s) used to cost a wait
  for every phone system on it, every round: with 5 phone systems the other engines' `live` reads came 30 to 61 s apart, and from about 5
  their phones read stale. Now the round's agent (`collector.RoundAgent`) stops once the agent cannot be reached (`httpx.ConnectError`,
  `ConnectTimeout`, `NoAgentError`: one is enough) or once `AGENT_SLOW_MAX` (2) reads in a row failed slowly (each after `AGENT_SLOW_S`,
  5 s, or more: no answer, or that 500); any answer, or a quicker failure, starts the count again, so an agent that answers `live` but not
  `status` is still read. Its database (`collector.RoundEngine`) stops once a connection could not be opened (refused, timed out,
  `EngineBusy`) or failed with `OperationalError` (lost, cut, past the statement limit); a failure that leaves the connection working (one
  domain's data) ends only that read. The round's other reads are not made and are stored as that same failure (`live_error`,
  `usage_error`), which is what they would have read. **Per-round worst case for one failing engine, whatever its phone systems:** a dark
  one (nothing answers a connect) 10 s (one agent connect, one database connect); a hung one (connections taken, nothing answered) 35 s (two
  agent reads of 10 s, one database connection cut at `MONITOR_DB_HOLD_S`); 14 s for a hung FreeSWITCH. Measured over 6.5 minutes with
  five phone systems on the failing engine (`test_an_engine_that_fails_slowly_never_holds_the_others_up_whatever_its_phone_systems`, the
  waits on the fake clock): its rounds took at most 10 s and 35 s, and the other engine's `live` reads came at most 20 s and 35.5 s
  apart, inside `STALE_AFTER_S`, its phones never unknown. Before, the same test measured rounds of 60 s and 150 s. Two engines hung at
  the same time would not stay inside it (35 s each, read in turn); a thread per instance is the remedy if that becomes likely.
- **What a failed read stores** is the exception's type name, never its message (which can hold the agent's URL): `collector.error_name`.
  It adds vox-agent's HTTP status when it answered (`AgentError 404`: an operation or a domain the engine does not allow), which WP3's "the
  exception's type name" did not; `NoAgentError` stays as it is for Platform's "no agent". `status` is answered only by
  `agent.engine_failure`, as WP3 says. A `live` answer keeps only its registrations, channels and gateways, each an object.
- **`system_status`.** `live_at` is the latest read (good or not), with `live_ok`, `live_error`; `active_calls` is the domain's channels
  grouped by call and `trunk_channels` the legs on each `trunk_profiles` profile, `{key: n}` with zeros, both null when the read failed.
  `trunk_channels` is also null with no `trunk_profiles`, and from an agent that sends no channel `profile` (older than 0.3.0: told by its
  channels, or, with no call in progress, by its last well `status` carrying `operations`). `carrier` is `{state: up | some_down | down,
  since}` over the organization's carrier gateways as the rules judged them (two reads to go down), null while none has been read. The
  organization's carrier gateways are those the instance's `routing` names, as the compiler uses them.
- **Usage** (`app/monitor/usage.py`, SQL in PhotonConsole's shape): every 300 s from the monitor's start, not "offset 150 s from the
  worker's drift check": the two are separate processes with their own clocks, and each holds at most one engine connection at a time
  anyway. Each phone system's figures are read on a connection of their own (a few short reads: the 7-day count, the extensions, then for
  each timezone its windows, the peak and each trunk's minutes and peak), one at a time per instance, rather than one connection for all of
  an instance's phone systems, so a big instance stays inside `MONITOR_DB_HOLD_S`. A failure of the engine's database ends the round's usage
  reads (the rest are stored as that failure, above), and the phone systems whose last read failed go last (the longest unread first among
  the others), so one that always runs past the statement limit never keeps the others from theirs. `system_status.usage` is `{timezone:
  {dayStart, monthStart, cdrCount7d, enabledExtensions, totalExtensions, concurrentCallsPeakMonth, extensions: [{extension, enabled}],
  trunks: [{id, engineGatewayId, minutesToday, minutesMonth, minutesMonthInbound, minutesMonthOutbound, inboundAttribution,
  channelsPeakMonth}]}}` for the organization's site timezones (the published document's sites first, each once, real ones only, at most 5).
  The trunks are every carrier gateway of the instance (its upstreams and `own_gateways`) by key. The time is the monitor's, passed in
  (PhotonConsole used the engine's `now()`), a gateway leg is matched with `starts_with` (the same as PhotonConsole's `LIKE` for a gateway
  id), minutes are rounded in Python, `enabled` reads `'true'` as text and as boolean. A failure keeps the last figures and their
  `usage_at`, and sets `usage_error`; `monitor_state.last_usage_at` follows a good read.
- **911 and 933** (§3.7 `emergency_call`, a path of its own beside the cycle, which carries these problems through): a call in progress
  whose leg dialed 911 or 933 (an outside line's 8 or 9 before it too) opens its problem from `live` at once, subject `call:<the call's
  id>`, since its first leg's start, at the caller's site when the extension is known; it closes with the reason "call ended" on the first
  answered read of its phone system that no longer shows it (held while that phone system's `live` fails). Every 60 s, the outbound a-legs
  that ended in the last day (`end_epoch`, so a long call is not missed; 10 minutes until 2026-12-23) that `dashboard.is_emergency` takes, and that no
  `emergency_call` problem open, or closed in the last day and a half hour (`EMERGENCY_REMEMBER`), already tells (the same subject, or until §5's
  check of a channel's id against its record's: the same phone system and extension with starts within 60 s), open and close in the same
  round. Review of WP5: problems were matched by `opened_at` within 30 minutes, so the record of a call longer than about 20 minutes opened
  a second problem (WP7 would have mailed a second 911 alert); a record is read at most a day after its call ended, and the call's live
  problem closes when it ends, so matching by `closed_at` covers every call whatever its length. Words: "911 was called from Pat Pastor
  (101) at Main office." and for 933 "… (933 is the 911 address check.)"; data `{dialed, extension, phone_system, source: live | record}`;
  never a caller's number. 933 opens its problem too: WP7 mails only 911.
- **Outside calls failing** (`System.outbound_failing`, `trunk_trouble`): from the same read, `dashboard._trunk`'s test (the last 3 outbound
  calls of the last hour, 911 and 933 aside, all with carrier causes), kept from the last good read while the records cannot be read.
- **The heartbeat.** `monitor_state.last_cycle_at` is written after a pass in which a round stored what the rules decided or the call
  records (a round of the usage figures alone does not count), and every 15 s while nothing is due (or there is no instance) **and no
  instance's latest round failed** (`Due.failing`, set by a round that raised, cleared by one that stored). Review of WP5: as first built,
  only a pass whose every round failed wrote nothing, but a round marks its reads done before it makes them, so the passes between failed
  rounds were idle ones and wrote it (in a 10-minute probe, 28 heartbeats among 69 failed rounds), and a usage round wrote it every 5
  minutes: a monitor whose every round raised was never told. Now it is, 5 minutes after its last stored round (tested over 8 minutes of
  passes as `collector.main` makes them). One engine whose rounds raise beside others that complete keeps the heartbeat fresh; the
  watchdog's look at each engine tells staff of it (below). status_event older than 90 days is removed at start and once a day.
- **The watchdog** (`app/monitor/watchdog.py`, from the worker's tick every 60 s, before the engine jobs so a long publish never holds it
  off): stale is `last_cycle_at` 5 minutes old, or no row while the worker has watched for 5 minutes. "PhotonVox: monitoring stopped" to
  `OPS_ALERT_EMAIL` once, then hourly; added: "PhotonVox: monitoring is running again" once it is back. **Each engine too** (review of
  WP5, decision 9): a round that raises (a login that cannot be unsealed, a published document that no longer validates, a write the
  database refuses) reaches no rule, so no `monitoring_blind` opens and `instance_health` simply stops. While the monitor's heartbeat is
  fresh, an active or standby instance whose `instance_health.collected_at` is 5 minutes old (or, with no row, that the worker has seen in
  that role for 5 minutes, so a role change is given its time) is named in "PhotonVox: engines not monitored": once, again hourly or when
  another joins them, and "PhotonVox: every engine is monitored again" when none is left. Not judged while the monitor itself is stopped.
  What it told is the worker's own memory (a restarted worker tells once more). `OPS_ALERT_EMAIL` (`settings.ops_alert_email`) arrives
  here, empty by default: nothing is sent, the worker logs it. WP7 reuses it.
- **Phone providers** (`app/monitor/providers.py`): `Phone`, the `PhoneProvider` protocol, `door` and `extension` from the stored endpoints
  (ids the endpoints' own; `registered` true while working, false offline or never seen, null while unknown), `desk` and `app` giving
  nothing until Step 4 and A1. `FEED_KINDS` (door, desk, app) is the feed's `phones[]`. The collector does not use them; WP8 and WP10 do.
- **`classify.firmware` drops a MAC-shaped firmware** (WP1's critical module, with its test rows): the no-address test found a Fanvil that
  sends its MAC where its firmware would be stored as its firmware.
- **Done-when #3 is tested as the engine reporting itself broken** (a required profile down in two reads): staff `engine_down` at the
  second read, the organization's `engine_down` once the trouble has lasted `ENGINE_GRACE_S`, no site or phone problem. A registration
  collapse across two organizations has its own test, as WP1 built it (departure (2), still for the lead): staff `registrations_drop` at
  once, the sites held, then each organization's own `site_offline` with `cause: wide`, never `engine_down`. **So done-when #3 as written
  ("an engine collapse gives `engine_down` and no site problems") is met only for the engine's own report until the lead or Connor
  decides departure (2), before WP7 mails anything:** if the plan's wording stands, the rules change and this test gains the collapse
  case; otherwise done-when #3 is amended to the engine's own report.
- **Not stored yet:** the feed's per-extension registration figures (`extensions[].registered`, `registrations` by class,
  `totals.registeredExtensions`) for every extension of the domain, those outside the document included. §3.9 has no column for them
  (`endpoint_status.devices` covers the document's endpoints only). Step 5 holds only 0015 and 0016 (0017 is Step 4's), so WP10 cannot
  have a migration of its own: **WP7's 0016 adds `system_status.registrations`** (JSONB, null until filled), and the collector's
  `_store_round` fills it in WP7 from each `live` read by PhotonConsole's rule (`figures.registration`), null when the read failed, so
  WP10's feed has its source (review of WP5; the lead may move it, but not to a number Step 5 does not hold).
- **Scripts.** `smoke-stack.sh` waits for the worker and the monitor to be healthy, checks the monitor's pass in `monitor_state` (as
  `vox_system`), and prints the advisory lock and their memory. `deploy.sh` waits up to two minutes for the monitor to be healthy after `up`
  and prints it (it needs no wait before: its next pass is in the database and its lock passes on); one that is not healthy by then is a
  loud warning, and the deploy exits non-zero after its other checks (review of WP5: it used to carry on). It also warns when the host's
  `.env` does not set `OPS_ALERT_EMAIL` (looked for with `grep -q`, never printed): without it the watchdog only logs. `rehearse-deploy.sh`
  checks the monitor healthy and its pass written, and its stale "migrations at 0008" check became the image's own `alembic heads`; **not
  run** (it builds images on LXC 800).
- **Tests.** `tests/api/test_monitor_collector.py` (30 tests after the review) and `tests/api/test_monitor_usage_sql.py` (14) pass on LXC
  800 as `VOX_TEST_PROJECT=photonvox-test-wp5`, `VOX_TEST_DIR=/root/vox-test/wp5`: a scripted agent behind the real `connect_monitor` (only
  `MonitorAgent` replaced), a fake clock, and `fpbx_test` with `v_xml_cdr` (`fpbx.create_call_records`) read through a login that, like
  `photonvox_ro`, cannot read `network_addr` or `password` (`fpbx.reader`). The usage SQL equals `figures.py` on all four samples (in their
  own timezone and two more) and values worked out by hand from PhotonConsole's query text, ties included, and its windows are Postgres' own
  where midnight is skipped or repeated (Havana, Santiago). `tests/unit/test_monitor_collector_parts.py` covers the parts that need no
  database on the runner. The full suite with `COVERAGE=1` in the same project: 1938 passed, 7 skipped; every critical module at 100%
  (`classify.py` included after its change); `collector.py` at 98% (what is missed: a failed clean-up, the lock's own failures, two
  branches). `scripts/smoke-stack.sh` in the same project: every check passed, `monitor running healthy` beside `worker running healthy`,
  its pass written to `monitor_state`, the advisory lock held, 59 MiB of its 128 (worker 66, api 78). **After the review** (same project):
  the review's new tests on LXC 800 (a dark and a hung engine with five phone systems, every round failing for 7 minutes, the usage order, a
  40-minute 911 call) each fail against the collector as first built and pass now; the test of an engine whose rounds fail beside a good
  one (the watchdog's new look) passes too; the full suite with `COVERAGE=1`: 1950 passed, 7 skipped, every critical module at 100%,
  `collector.py` at 98% (the same lines as before; `RoundAgent`, `RoundEngine` and the new paths fully covered), `watchdog.py` at 100%;
  `smoke-stack.sh`: every check passed, the monitor healthy beside the worker, its pass written, the lock held, 59 MiB of its 128.
  `deploy.sh` was run only against local fakes of `ssh`, `curl`, `rsync` and `node` (healthy: exit 0; not healthy: the warning and exit 1;
  `OPS_ALERT_EMAIL` missing: its warning).

### WP6: the customer level (the first useful pane; **deploy checkpoint A**)
- `routes/dashboard.py`:
  - the Phones card reads `endpoint_status`;
  - `problems[]`, `since`, `no_phone`, the outage and `sources` are added;
  - "Right now" keeps its request-time `live` read.
- `routes/summary.py` per §3.12.
- **Web:**
  - Move `phone()`, `timeIn()`, `length()` and `plural()` to `lib/format.ts`.
  - Move `Meter` and `Tile` to `components/ui.tsx`.
  - Add `lib/usePolling.ts`, which polls only while the page is visible and is tested with fake timers.
  - `<Problems>`, the Phones card changes, the nav badge and the site-home status card.

**Done when:**
- The remote suite passes: dashboard, summary and its contract, isolation and site scope.
- `cd web && npx tsc --noEmit -p tsconfig.app.json && npx vitest run --coverage` stays at or above 98/85/88/98. There is one test per state: all
  working, one offline with since, a site outage in one sentence, engine down, blind, stale, GDMS not connected, extensions without a phone, an
  app device, a viewer without the capability (no buttons), and a user (NotForYou).
- The screenshots `dashboard`, `dashboard-site-outage`, `dashboard-engine-down` and `dashboard-blind` are taken at three sizes and looked at.

**As built (branch `s5/wp6`, on `lead` with WP1–WP5).** Where the build departs from §3.12 and the list above, the code is the spec for
WP7–WP10:
- **A pure module decides what customers see** (`app/monitor/pane.py`, CRITICAL, 100% from `tests/unit/test_monitor_pane.py`), and
  `app/monitor/reads.py` reads the rows for it. Words are the rules' own (`rules.phone_verdict`, the problems' words); the module only
  chooses which apply and counts. The dashboard, the nav badge and `/v1/summary` all use it, so they agree.
- **Whether the snapshot can be shown** (`pane.view`): `none` (the monitor has not read this phone system: no `system_status` row),
  `stale` (its `live_at`, written on every read good or not, is older than `SNAPSHOT_STALE_S` = `STALE_AFTER_S` + `LIVE_EVERY_MAX_S` = 90 s),
  `engine_down` (the instance reads `engine_down`, or the organization's own `engine_down` problem is open), `blind` (its `live` is not
  answering and the instance is `blind` or `unknown`, or `live` has failed for `STALE_AFTER_S`; one failed read is not blindness), or `ok`.
  Only `ok` shows phones online or offline. Otherwise the card says the one sentence ("Live phone status isn't available yet." / "…right
  now." / `CUSTOMER_ENGINE_WORDS` / "We can't see this phone system right now.") with its since, and the counts are **null, never 0**. A
  `blind` instance whose phone system's `live` still answers shows its phones as read (WP1 as built).
- **`instance_health` is staff's** (0015), so the route reads it as the system, and only the instance's state, its since, the states the
  rules gave this organization's sites and FreeSWITCH's last restart (for §3.1's restart sentence) leave `reads.py`. Everything else
  (`system_status`, `endpoint_status`, `problem`) is read as the person, so row-level security is the second line behind the routes' own
  site filter. Only customer problems are read.
- **The Phones card** (`phones`, replacing the live-derived one; `dashboard._phones` and its app-profile unit test are gone, `classify`
  covers the app and `pane` counts it):
  - a phone is an endpoint the rules monitor (`rules.site_members`: a user's extension or a door station a fixed device has used, or one an
    admin marked expected). `online` (working or working_unverified) of `total`, `unknown` (held or stale), `devices`;
  - `offline[]` keeps `extension`, `name`, `site` and adds `id`, `kind`, `since`, the verdict (`verdict`, `tone`, `whose`, `words`) and
    `folded`: at a site in outage, a phone without its own `phone_offline` problem is told by the site's sentence and not listed. An
    expected extension no phone has used reads "Expected, but no phone has connected to it yet.";
  - `sites[]`: per site with phones, its state (the rules' last, from `instance_health.rules_state`; one not judged yet reads from its phones
    with `rules.site_verdict`), the counts, `outage` (that state, or its `site_offline` problem open), the outage's words and since, and
    the summary's `summary`/`short`;
  - `no_phone` (never seen, not monitored: "N extensions without a phone", never offline), `app_only` (those only the PhotonVox app has
    used), `not_monitored` (set to "no"), `apps` (app registrations, never a phone online), and `state`, `words`, `since`, `as_of`, `stale`;
  - `checking` (`pane.checking`): while the rules hold phones unknown, why, in the rules' words, and since when: within `ENGINE_GRACE_S`
    of FreeSWITCH restarting, §3.1's "The phone engine restarted; phones are reconnecting." (`restarted`); otherwise the engine's own word
    (`engine`: "The phone engine is reconnecting phones."), PhotonVox's inference (`held`: `HELD_WORDS`), a missing read (`stale`) or
    PhotonVox unable to see (`blind`). Phones being checked are never offline and never count against the card's color. A site the rules
    still hold for the grace but whose phones all read again says what they read, not "Checking the phones";
  - `unverified` and `unverified_words`: phones online on a profile that does not ping (decision 4); the card says once that a pulled
    cable shows only when the registration expires (the tail of `phone_verdict`'s own words, kept level by a test).
- **`problems[]`** (`pane.troubles`): open customer problems at the person's (or the chosen) sites and those with no site, the most urgent
  first (911 and the 911 route, then the engine and the carrier, then sites, then the rest; back to normal last; then severity and since).
  Each has `whose`, `words`, `since`, `site_name`, `cleared_at` (back to normal while it waits out `RECOVER_AFTER`), an acknowledgement as
  made (who by name, the note) and **`meanwhile`**, added: what callers get while the phones are offline, from the site's `unreachable` and
  the user's `voicemail` (§3.7 asks it of the emails; WP7 can reuse `pane.meanwhile`). Where the PhotonVox app is still connected on the
  extension and the user's `ring` is not `desk`, the extension is registered, so calls "ring the PhotonVox app, then go to voicemail"
  (or only ring it, with the user's voicemail off); a site outage says the app rings where it is connected.
- **`sources`** = `{engine: {state, since, as_of}, gdms: {state, as_of: null}}`. `engine.state` uses the view's names above, not the
  feed's `ok|stale|unavailable` (WP10 maps them). The monitor reads no GDMS status yet (`phone_verdict` gets `gdms=None`), so `gdms.state`
  is `not_connected` ("not connected yet") until Photon's GDMS account is connected (Step 4's `gdms_connection`, on `lead`), then
  `connected` ("each phone's status is on the Phones page"): never "not connected yet" while it is. `ok` arrives when the monitor reads it.
- **Added routes**, both `require(VIEW, sites=True)`, in `test_site_scope.SITE_AWARE` and walked by `test_tenants.py`, both from the
  snapshot, never the engine: `GET /tenants/{id}/problems` (`{problems, open}`, the Dashboard nav item's badge, asked on every page: it
  reads the open problems alone, `reads.problems`, not the endpoints nor the engine's state) and `GET /tenants/{id}/dashboard/phones?site=`
  (`{published, site, timezone, phones, problems, sources}`: a site home's status card, so a page that shows only the phones' state never
  makes the Dashboard's request-time engine read nor waits on it). "Right now" (calls in progress, lines) stays the request-time `live`
  read of `GET /tenants/{id}/dashboard`.
- **Acknowledge and Snooze are not built here.** §3.12 puts them in `<Problems>`, but WP7's package lists the acknowledge and snooze routes
  and the buttons (snooze needs 0016's `alert_setting`). `<Problems>` shows an acknowledgement already made, and its only action is "Fix
  the 911 address" (to Sites) on `emergency_address_invalid` for people with `vox.site.emergency`. Done-when's "a viewer without the
  capability (no buttons)" is tested against that; WP7 adds its buttons in the same list.
- **`/v1/summary`** (`pane.org_line`, `pane.across`): once the monitor reads the phone system the line counts phones ("5 of 5 phones
  online") and names what is wrong ("Main office lost its connection", "outside calls are not getting through", "911 calls will not go
  through right now", "911 was called", "a 911 address needs fixing", the phone system's own changed/failed words). `down` for an open
  site outage, engine, carrier or 911-route problem; `attention` for any other open problem, any phone offline, or the phone system's own
  attention; `unknown` while **any** phone reads unknown and nothing else is wrong, never `ok` ("2 of 7 phones online · 5 being checked ·
  the phone engine restarted"; "Checking all 7 phones" when none is known online, never "0 of 7"). A 933 call (the 911 address check)
  opens an `emergency_call` too (WP5's collector): the line says "933 was called (the 911 address check)", never "911 was called", and it
  raises nothing. `sites[]` has a line per site with phones (`down` / `attention` / `unknown` /
  `ok`, "Lost its connection · 0 of 3 phones online", "2 of 3 phones online", "Checking the phones"); none while the engine is down or the
  snapshot can't be shown. Before the monitor reads it: the old line with "phones not monitored yet"; stale or blind: the phone system's
  words with "phone status isn't available right now" / "we can't see the phones right now", `unknown` unless the phone system itself needs
  attention; engine down: `down` with `CUSTOMER_ENGINE_WORDS`. Across organizations: "N of M phone systems need attention · X of Y phones
  online across K organizations" once any is monitored (the worst state; ok before unknown), else the old wording. **Who sees what:** the
  line keeps to the sites where the person may view the phone system (a person limited to some sites hears only of theirs, and the cache
  is per organization and site reach); a person who may not view it (a plain user) gets the phone system's own state alone, now without
  "phones not monitored yet"; staff with no grant see all of it, audited as before. Every answer in the tests is validated against the
  vendored contract.
- **Web.** `api/monitor.ts` (`MonitorView`, `PhoneRow`, `SiteStatus`, `PhonesCard`, `Trouble`, `Sources`, `Troubles`; `CustomerLine` waits
  for WP9); `components/PhonesCard.tsx`, `components/Problems.tsx` (with `useOpenProblems` and the badge, asked on every page and every 30
  s while visible, only for people who may view the pane) and `components/SiteStatus.tsx`; `lib/usePolling.ts`; the moves to
  `lib/format.ts` (`whenIn` too) and `components/ui.tsx` (`Meter` gains the `info` tone: phones being checked color the bar blue, never
  red, and with none known online the card shows "—", not "0 of N"). The site home's card reads `GET …/dashboard/phones?site=` and its
  badge says what `/v1/summary` says of the site (the engine down is "Down"). Shared files changed by a few lines: `App.tsx` (the site
  home), `Layout.tsx` (the badge), `types.ts` (the Dashboard's fields), `Sites.tsx` (a `status` slot under the site's title: the status
  card sits under the page's heading, not above it; the "that site alone" test holds). `DashboardPage` tells a person without
  `vox.phone_system.view` the page is not theirs and asks the API nothing. Below 900 px the Phones card comes first across the row and the
  outside lines last. With the snapshot readable, "Right now"'s calls card says "Not available right now." when the request-time read
  fails (it said "isn't switched on yet").
- **WP0's screenshot items, done here:** `SHOT_PORT`, fixtures looked up by path and query, and the Dashboard's answer for the organization
  home and a site home (`org-home` showed the error state before). The Dashboard's fixtures live in `web/scripts/fixtures/dashboard.mjs`,
  so the shared `screenshots.mjs` changes by a few lines (§3.12). The shots ran with `SHOT_PORT=5196`.
- **`scripts/demo-dashboard.sh`** adds the monitored parts (read as the system). On the dev stack the monitor is off, so its card says the
  status isn't available yet; S9 turns it on.
- **Tests.** `tests/unit/test_monitor_pane.py` (33 tests, `pane.py` at 100% line and branch, every kind of summary line validated against
  the vendored contract, the 2026-12-11 replay of `test_monitor_timelines.py` stored and read back as customers see it) and
  `tests/api/test_monitor_pane_api.py` (18 tests): the real monitor (WP5's rig, a scripted agent and a fake clock) feeds the routes, which
  are read back: before the first read, all working then a cable pull, a site outage, a FreeSWITCH restart (its uptime going down) with
  phones re-registering, the engine reporting itself broken, a silent agent, a stale snapshot, extensions without a phone and the app, a
  desk phone offline whose user has the app, GDMS connected, who sees what (another organization, a stranger, a plain user, a person
  limited to one site, the whole organization, across organizations), staff rows never shown, an acknowledgement's name, the site
  home's card, the badge reading the problems alone, and the snapshot routes never reading the engine; every `/v1/summary` answer is
  validated against the contract. `test_tenants.py` walks `/problems` and `/dashboard/phones` for isolation and a token;
  `test_site_scope.py` lists both. `test_dashboard_api.py`, `test_summary.py` and `tests/unit/test_dashboard.py` follow the moved card (a
  plain user's summary no longer says "phones not monitored yet"). On LXC 800 as `VOX_TEST_PROJECT=photonvox-test-wp6`,
  `VOX_TEST_DIR=/root/vox-test/wp6`, `COVERAGE=1 scripts/remote-test.sh`: 2185 passed, 7 skipped; every critical module (27) at 100%,
  `pane.py` included; `reads.py` and `routes/summary.py` at 100%, `routes/dashboard.py` at 98% (the two misses predate WP6: the address
  loop's branch and the cache's clean-up). The API unit tests on the runner: 1610 passed, 3 skipped. Web: `npx tsc --noEmit -p
  tsconfig.app.json` clean, `npx vitest run --coverage` 536 passed, 98.86 / 92.81 / 98.36 / 99.43 (statements, branches, functions,
  lines) against 98 / 88 / 85 / 98, nothing lowered; `src/pages/monitor.test.tsx` has one test per state of the list above (phones being
  checked after a restart, every phone being checked, and phones the engine doesn't ping among them), the badge and the site home.
  Screenshots (`SHOT_PORT=5196 node scripts/screenshots.mjs dashboard`, then `-home`): `dashboard`, `dashboard-site-outage`,
  `dashboard-restart`, `dashboard-engine-down`, `dashboard-blind`, `org-home` and `site-home` at 1440×900, 820×1180 and 390×844, no
  horizontal scroll, looked at; the narrow layout and the site card's place changed after looking.
- **For the lead or Connor.** Deploy checkpoint A (0015, the `monitor` service, this package) is Connor's (§9 #1). After it, Hickory's
  card reads "N of N online · M extensions without a phone" unless its unused extensions are marked expected (§9 #8; marking needs WP8's
  route); if CT 600's profile turns out not to ping, the card also says a pulled cable shows only when the registration expires. The
  trunk card's "Photon has been told." is unchanged until WP7 (`notified_at`). Whether the site home becomes the site's whole dashboard
  is still §9 7f. The Dashboard itself still waits for its request-time engine read before it shows the snapshot's parts (as it did
  before WP6; `HttpAgent`'s read timeout is 310 s): splitting it into the snapshot route and a bounded "Right now" read is left for a
  later package. WP5's open item (departure (2), the registration collapse) is untouched: `rules.py` is not changed here.

### WP7: alerts (migration 0016)
- 0016 also adds `system_status.registrations` (JSONB, null until filled), which the collector fills from each `live` read by
  `figures.registration`: the feed's per-extension registration figures, which WP10 serves (WP5 as built, "Not stored yet").
- `api/app/alerts.py`:
  - `due()` and `recipients()`, both pure and CRITICAL;
  - the sweep in the monitor process, after each cycle;
  - the outbox, the ceilings, the retries, `MAIL_SINK`, `MONITOR_ALERTS`, `OPS_ALERT_EMAIL`;
  - the staff daily summary.
- **Routes:**
  - alert settings and recent alerts;
  - `POST /tenants/{id}/problems/{pid}/acknowledge`;
  - `POST /tenants/{id}/sites/{sid}/snooze`;
  - platform maintenance;
  - all of them audited.
- `dashboard._trunk`'s words follow `notified_at`.
- **Web:** `pages/Alerts.tsx` (the fixed alert list, per-site confirm time, the per-phone alert off by default, open hours only, extra
  addresses, recent alerts with their status), and Acknowledge and Snooze in `<Problems>`.

**Done when:**
- The unit tables pass:
  - the confirm window;
  - recovery only after a start notice;
  - re-announcement within 1 h suppressed;
  - the ceilings, with the "last email" line;
  - 911 exempt from everything;
  - demo and simulated never mailed;
  - maintenance and snooze hold partner mail and not staff mail;
  - a technician limited to some sites gets only theirs;
  - a person who has left gets nothing;
  - `staff` mode sends to staff only.
- The API tests with a capturing `Sender` prove:
  - one email per person per sweep;
  - after a stop following recording and before sending, the restart sends once;
  - a failing sender retries with a growing wait and never delays the collection;
  - `production_safe()` refuses `MAIL_SINK`, and refuses `on` without a Postmark token.
- The rule functions are at 100%.
- The `settings-alerts` screenshot is taken at three sizes.

**As built (branch `s5/wp7`, on `lead` with WP1–WP6).** Where the build departs from §3.7, §3.9, §3.12 and the list above, the code is the
spec for WP8–WP11:
- **Two modules, as the rules and the pane are split.** `app/alerts.py` is pure and CRITICAL (100% line and branch from
  `tests/unit/test_alerts.py` alone): `due()`, `recipients()`, `held_until()`, `ceiling()`, `mails()` (the emails of one sweep with their
  status), `compose()` (the words), `is_open()` (open hours), `summary()` and `digest_due()` (the staff daily summary), `retry_wait()`.
  `app/monitor/outbox.py` does the I/O: the sweep, the outbox's sender, the rejected-address problem and the daily summary. §3.7's "the
  sweep in alerts.py" is the outbox's.
- **Migration 0016** follows 0015 (`lead`'s chain: 0011 → 0017 → 0015 → 0016; `test_migrations.py`: 0016 out of `HELD_ELSEWHERE`, into
  `ADDED` and `MERGED`, and its downgrade test). Beyond §3.9:
  - `problem.staff_notified_at` and `staff_recovery_notified_at`: Photon staff's notices beside the organization's (`notified_at`,
    `recovery_notified_at` are the partners'), since each audience has its own timing (engine and carrier problems reach staff at once and
    partners after 5 minutes). All four are recorded whatever was sent (alerts off, nobody to tell, the demo), so switching alerts on never
    mails a problem that was already open.
  - `alert_mail` is one row per email: `audience` (partner | staff), `event` (start when it tells of any start, else recovery; digest for
    the daily summary), `problem_ids`, `to_person_id`/`to_address`, its `subject` and `body` (recorded before it is sent, so a restart sends
    the same email), `exempt` (it tells of 911: no ceiling), `status`, `reason`, `reference` (Postmark's id), `tries`, `next_at`. Its
    `tenant_id` is the organization it is about (partners' email only), null for every row of Photon staff's, the ones never sent
    included, and for one email covering several organizations (row-level security then keeps it staff's; the organization's
    recent-alerts list counts it without showing it). The app role only reads it; nothing in the API writes it.
  - `alert_setting` as §3.9 (`sites` holds `snoozed_until` too); the app role writes only in its own name (`updated_by`), never deletes.
  - `system_status.registrations` (WP5 as built): `collector.registrations()` fills it from each `live` read, `{extension: {registered,
    fixed, soft, app}}` by PhotonConsole's rule (registered when some registration answers pings; a unit test holds it equal to
    `contract/console-feed/figures.py`'s `registration` on every class), null when the read failed. WP10 serves it.
  - `monitor_state` is unchanged: the daily summary's "once a day" is its own `alert_mail` row.
- **When** (`due`). Every hold runs from the problem's own start (`since`), not from when its row opened. So the organization's
  `engine_down` rows, which open once the trouble has lasted `ENGINE_GRACE_S`, reach partners at once on opening (`NOTIFY_AFTER` from the
  trouble's start, as §3.7 means), and `monitoring_blind` (opened after `BLIND_AFTER_S` of silence) reaches staff on opening. Staff are copied
  on the customer kinds `engine_down`, `trunk_trouble`, `emergency_route_down`, `emergency_call` and `emergency_address_invalid` at once,
  and told of their own kinds at once; never of a site or a phone. A problem back to normal before its hold (a blip) is never mailed. The
  per-phone alert counts from the phone's `since`, also for a phone given its own problem after its site's outage closed (WP1 as built).
- **Recovery** goes only to an audience whose start email went out (queued, sent or failed; in the shadow week, its shadow copy), and only
  for a problem closed as `recovered`: never one folded into the site's or the engine's problem, removed, renumbered or no longer
  monitored, nor a 911 call (it ended) or a rejected address (entered again). A recovery whose start was never sent (alerts were off, nobody
  to tell, a ceiling) is recorded as not sent ("Its start was not emailed, so its end is not either.").
- **Re-announcement** (photonboard's rule), **for each audience by its own notices**: a problem of the same kind and subject coming back
  within `REANNOUNCE_AFTER` of that audience's recovery email (one that went out: queued, sent or failed, or its shadow copy; not one
  recorded as not sent), or for partners of an acknowledged one closing, waits until that hour has passed for that audience, and is mailed
  then if it is still open. So "within 1 h, not announced again" never hides a problem that lasts, an audience never told of the earlier
  problem is not held by it (Photon staff's recovery email of a blip the partners never heard of holds nothing of theirs), and an
  acknowledgement never holds Photon staff's email (`alerts.held_until`, keyed by audience, kind and subject).
- **Holds for partners only**: an acknowledgement (§3.7's "stops re-announcements": it holds the problem's own start email too, and the
  next one's for an hour after it closes), the site's snooze (at most 7 days, `alerts.SNOOZE_MAX`), the engine's maintenance window (at
  most 2 days ahead, `PUT /platform/instances/{id}/maintenance`), and for the per-phone alert the site's open hours (`is_open`: the
  document's site hours, US federal holidays as the engine's time conditions say them; a site without hours is always open). A snooze or
  window holds the start; a recovery of a start already sent still goes. Staff email is never held by these. **911 is exempt from all of
  it** (`alerts.EXEMPT_KINDS`): `emergency_call` (also once the call has ended: the sweep reads 911 calls closed in the last hour and not
  told; 933 is never mailed), `emergency_route_down` and `emergency_address_invalid` (a rejected 911 address: the Alerts page says "911
  alerts are never held back", and a site's snooze, offered on a site outage, must not silence it), to partners and staff at once, from
  every hold, snooze, acknowledgement, maintenance window, re-announcement rule and ceiling.
- **Recipients** (`recipients`): the organization's partner people (`Access.source = partner`) who hold `vox.phone_system.view` at the
  problem's site (today the owners and admins), else its own owners and admins, then the extra addresses (each once, never one a person
  already gets), minus personal opt-outs; for a problem with no site (the engine, outside calls), anyone who holds it somewhere, a
  technician limited to some sites included. Opt-outs come before the fallback: a partner who opted out lets the organization's own people
  be told. An organization the directory removed is told nothing. Worked out at each sweep from the directory copy, and the sender checks
  again that a person still has access before sending (a retry an hour later never reaches someone who left: "Not sent: the person no
  longer has access to PhotonVox."), to every organization the email is about: one email covering two organizations is not sent once
  the person's access to either ended, since it tells of both (the other's problems still show in its pane).
- **Ceilings are counted from the outbox** (photonboard keeps them in memory, so a restart reset them): what was queued or sent, not exempt,
  in the last hour and day, per person (or extra address) and for the installation. Photon staff's address has the installation's ceiling
  only. An email over a ceiling is recorded as not sent with the reason; the last one before a person's ceiling says so (`alerts.LAST`).
- **Modes** (`MONITOR_ALERTS`, default `off`): `off` records every email as not sent with its words (so the recent-alerts list shows what
  would have gone); `staff` records the partners' emails as not sent and sends Photon staff one shadow copy of each distinct email, headed
  with who it would have gone to (one email per person per sweep holds for partners; the staff address gets its own email plus one shadow
  per distinct email); `on` sends. The demo organization and a simulated engine are recorded as never mailed (staff's too), and an
  organization with nobody to tell, and a missing `OPS_ALERT_EMAIL`, are recorded with their reasons. **The sender goes by the mode when
  it sends**, not when the email was queued: switched to `off` (the way back), nothing queued goes, the retries waiting included
  (recorded as not sent, `alerts.OFF`); switched to `staff`, the partners' queued email does not (`outbox.SHADOWED`) and Photon staff's
  does.
- **One email per person per sweep** across organizations: a partner's technician of ten customers on one failed engine gets one email
  listing every customer (tested with two organizations on one broken engine).
- **The sweep** runs after each monitor pass, at most every 5 s, and only records (one transaction: the emails and the notices); a failure
  is logged and tried next pass, never stopping the collection. **The sender** is a thread of the monitor process that sends only while
  this monitor holds the advisory lock, one email at a time with no transaction open while Postmark is waited on, each committed as sent
  at once; a failure waits 60 s, then 120, 240, 480 (`retry_wait`, doubling to an hour), and the fifth makes it `failed` (listed in the next
  daily summary). **Departure:** §3.7 says a failed email "is shown on Platform"; WP7 lists failed emails in the staff daily summary only,
  and WP9 shows them on Platform (handed over in WP9's list). No Postmark token: "Not sent: no Postmark token on this server." Tested with a sender that hangs: the monitor read on for
  four minutes meanwhile.
- **A rejected 911 address** (`emergency_address_invalid`, which no cycle owned) is opened by the sweep, once a minute, from
  `EmergencyLocation.status = 'rejected'` **where an active site uses it**: its key is the site's `emergency_location` in the published
  document (what 911 calls use) or in the draft (an address being moved to, or entered before the first publish); an address left under a
  key nothing uses, or a removed site's, is nobody's to enter again. Subject `location:<id>`, at its site, words "Photon could not validate
  Main office's 911 address: <staff's note>. Enter it again in PhotonVox (Sites)."; it clears when the address is no longer rejected (or
  no longer used) and closes after `RECOVER_AFTER`.
- **The staff daily summary** after 08:00 New York time: unconfirmed 911 numbers (ARCHITECTURE §11a), the User-Agents no table recognizes
  with how many phones send them (the top 20), and the alert emails that failed in the last day; demo organizations left out. With nothing
  to report it is recorded and not sent.
- **Email** through `app/mail.py`: `mail.send` takes the Postmark message stream; `mail.alert` sends on `ALERT_MAIL_STREAM` (default
  `outbound`; photonguard's pattern: give alerts their own `alerts` stream once Photon's Postmark account has it, so alerts never cost
  invitations or voicemail their reputation), with open and link tracking off and the subject on one line. The watchdog's emails use it
  too. `MAIL_SINK=file:<folder>` writes every email to a file (development, staging's S5). `production_safe()` refuses `MAIL_SINK` and
  `MONITOR_ALERTS=on` without `POSTMARK_TOKEN`; `alerts_problem()` refuses the latter in every environment, and the monitor and the worker
  refuse to start on it. `WEB_URL` (default `https://vox.photonind.com`) makes the email's link to the organization's dashboard.
- **The words** (`compose`): the subject names the organization (or "N organizations") and the most urgent kind ("PhotonVox: Cedar Works:
  a site's phones are offline", "… 911 was called", "… back to normal"; staff's "PhotonVox (staff): …"); each problem says where, the
  rules' own words, since when in the site's timezone, whose problem it is, what callers get meanwhile (`pane.meanwhile`, as the Dashboard
  says it), what to do (by kind, and for a phone by its cause), then a link. Any run of seven digits or more shows its last four. A 911 email
  says only that the call was made; never a Kari's Law notification.
- **Routes** (`app/routes/alerts.py`), each audited and in `test_site_scope.SITE_AWARE`; the two GETs in `test_tenants.py`'s walk:
  - `GET`/`PUT /tenants/{id}/alert-settings`: the mode, each site the person may view (with `can_change`), the extra addresses (null unless
    whole-organization), "email me", who is told now (counts: partner people are "Partner support" to customers), the ranges. A site the
    person cannot see is 404; one they see only as a user is 403 `not_your_site`; the extra addresses need the whole organization
    (`whole_organization`). Audited `alerts.settings_changed`.
  - `GET /tenants/{id}/alerts`: the last week's customer problems at the person's sites with what was emailed of each start and end, and
    the organization's recent emails (a person limited to some sites: only those to themselves): the partners' email only (`audience =
    partner`), never a row of Photon staff's. A recipient is named as the organization's people list names them: a partner's staff
    "Partner support", and someone whose access row is gone (the directory removes it; it may have been a partner's) "Someone who no
    longer has access" (`routes/alerts.FORMER`), never by name or address. An email with no words (never written: nobody to tell, the
    demo, its start not emailed) reads "(no email)" with its reason.
  - `POST`/`DELETE /tenants/{id}/problems/{pid}/acknowledge` (a note of up to 500 characters): an open customer problem the person sees; one
    with no site needs the whole organization. Audited `problem.acknowledged` (with `took_over`) and `problem.acknowledgement_withdrawn`.
  - `POST /tenants/{id}/sites/{sid}/snooze` (`until`, at most 7 days; null ends it). Audited `alerts.snoozed`, `alerts.snooze_ended`.
  - `PUT /platform/instances/{id}/maintenance` (staff). Audited `instance.maintenance_set`, `instance.maintenance_ended`;
    `/platform/instances` shows `maintenance_until`.
  - The Dashboard's problems and the nav badge's carry `actions` (acknowledge, withdraw, snooze: only what the person may do) and their
    site's `snoozed_until`. The Dashboard's ten-second cache holds the answer without them (it is shared by everyone who sees the same
    sites) and adds each person's on every request (`dashboard._personal`). An acknowledgement or a snooze clears that cache for the
    organization.
  - **The capability** is one constant, `routes/alerts.ALERTS = "vox.phone_system.build"` (§9 7e as proposed), mirrored by the web's
    `ALERTS`; reading needs `vox.phone_system.view`.
- **The trunk card** (`dashboard._trunk`) says "Photon was told at <time>." once Photon staff's email about the organization's open
  `trunk_trouble` went out (`routes/alerts.trunk_told`, from the outbox), "Photon is checking." before (and always while alerts are off).
- **Web.** `<Problems>` shows Acknowledge (a note, then Acknowledge), Withdraw acknowledgement, Snooze this site's alerts (1, 4 or 24 hours)
  and End the snooze, only as the server offers, and reads the Dashboard again after each. `pages/Alerts.tsx` replaces `Soon.AlertsPage`
  (and `shared.test.tsx`'s row): the mode, the fixed set of alerts with when and to whom, who is told, each site's confirm time, per-phone
  alert and open hours only (disabled where the site has no hours), its snooze with End the snooze, the extra addresses, "Email me these
  alerts", Save, the last week's problems with what was emailed, and the recent emails.
- **Tests.** `tests/unit/test_alerts.py` (43 after the review: every row of the done-when's unit tables, the words, open hours and holidays, the daily
  summary, the mail stream and sink, the registration figures against the contract, the migration's vocabularies; `alerts.py` at 100% line
  and branch from it alone) and `tests/unit/test_config.py` (the production and alert refusals). On LXC 800 (`VOX_TEST_PROJECT=photonvox-test-wp7`,
  `VOX_TEST_DIR=/root/vox-test/wp7`): `tests/api/test_alerts_sweep.py` (25 after the review, the real monitor with a capturing sender: a site outage mailed
  once after its confirm time and its recovery once closed; one email for two organizations on one broken engine; a restart sends once; a
  failing sender's waits 60/120/240/480 s then failed; a hanging sender while the monitor reads on; 911 and the 911 route at once through a
  snooze and a ceiling, 933 never; the demo on a simulated engine never; access ended before sending; maintenance, snooze and
  acknowledgement holding partners only and an acknowledged problem coming back not re-announced; off, staff (with the recovery's shadow)
  and a recovery after alerts were switched on; the ceilings from the outbox; a rejected address; the daily summary; the registration
  figures; a failing sweep; open hours only; and after the review: a partner not held by staff's recovery email of a blip, an
  acknowledged outside-calls problem coming back reaching staff at once, a rejected address only while a site uses it and through a snooze
  and a ceiling, a two-organization email stopped when access to one ended, switching off or to the shadow week stopping what is queued)
  and `tests/api/test_alerts_api.py` (21: the routes, who may do what, the recent email the organization's own and never naming a former
  member, and 0016's row-level security); `tests/api/test_monitor_pane_api.py` adds the Dashboard's shared answer with each person's
  actions. The full suite with `COVERAGE=1` (after the review): 2340 passed, 7 skipped; every critical module (29) at 100%, `alerts.py`
  included; `outbox.py` 95%, `routes/alerts.py` 95%, 99% in all. API unit tests on the runner: 1675 passed, 3 skipped.
  `scripts/smoke-stack.sh` in the same project: every check passed, the monitor healthy with its sender thread (alerts off), 61 MiB of
  its 128. Web: `make test-web`
  (tsc, then 551 tests) and `npx vitest run --coverage` at 98.9 / 92.91 / 98.42 / 99.45 (statements, branches, functions, lines) against
  98 / 88 / 85 / 98, nothing lowered. Screenshots (`SHOT_PORT=5197 node scripts/screenshots.mjs dashboard`, then `settings-alerts`):
  `dashboard-acknowledge`, `dashboard-snooze`, `dashboard-acknowledged`, `settings-alerts` and the WP6 dashboards with their new buttons, at
  1440×900, 820×1180 and 390×844, no horizontal scroll, looked at; the buttons' spacing and the snooze choices' label changed after
  looking. After the review `settings-alerts` was taken again at the three sizes (`SHOT_PORT=5211`: 5199 is another project's dev
  server) and looked at; the web's figures are unchanged (551 tests; 98.9 / 92.91 / 98.42 / 99.45).
- **After the review (2026-12-12).** Fixed, each with a test that fails on the code before it: the re-announcement hold keyed by
  audience (it held Photon staff after a customer's acknowledgement, and partners after staff's recovery email of a blip they never
  heard of); a rejected 911 address exempt like 911 and a problem only while a site uses it; the sender's access check across every
  organization an email covers, and the mode at sending; Photon staff's rows out of the organization's recent email, and former members
  never named; the Dashboard's cached answer decorated per person. Failed alert emails on Platform went to WP9's list (above).
- **Departure (2) of WP1 is still the lead's or Connor's**: a registration collapse reaches customers as site problems with `cause: wide`,
  which these rules mail on the site's confirm time like any site outage. With `MONITOR_ALERTS=off` (the default) nothing is mailed until
  that is decided.
- **Open decisions, built as settings with safe defaults:** (§9) 6, who receives HUEPC's alerts (built as §3.7 says: partner contacts,
  else the organization's owners and admins, plus extra addresses; no setting); 1, `OPS_ALERT_EMAIL` (empty: staff email is recorded as not
  sent); 7a/WP1, whether a phone that dropped alone at its site (`phone_or_site`) is mailed on the site's confirm time
  (`ALERT_PHONE_OR_SITE`, default off: only by the per-phone alert, as §3.7 says); 7e, the capability (`vox.phone_system.build`, one
  constant); 7b, quiet hours (none for urgent alerts; "open hours only" for the per-phone alert). And `MONITOR_ALERTS` itself: off until
  checkpoint B's shadow week (`staff`), then `on`.

### WP8: the extension and phone level
- The phone routes of §3.12, with `actions[]`, Check now and the expectation setting.
- `pages/Phones.tsx` and `pages/Phone.tsx`; `shared.test.tsx`'s list of Soon pages is updated.

**Done when:**
- Isolation and site-scope tests pass for each route.
- The web tests cover:
  - an app-device fixture;
  - an unknown kind;
  - disabled GDMS actions showing their reason;
  - Check now throttled;
  - NotForYou for a user.
- The `phones` and `phone-detail` screenshots are taken at three sizes.

**As built (branch `s5/wp8`, on `s5/wp7`; `lead` has Step 4's phones).** Where the build departs from §3.12, §3.13 and the list above, the
code is the spec for WP9–WP11:
- **Two modules, as the pane is split.** `app/monitor/phone_level.py` is pure and CRITICAL (100% line and branch from
  `tests/unit/test_monitor_phone_level.py` alone): each extension's verdict, its two columns, its devices, its page, Check now's answer.
  `app/routes/extensions.py` reads the rows and is CRITICAL too (100% from the API tests): it decides which extensions a person reaches.
- **Where the routes live.** §3.12's `GET /tenants/{id}/phones?site=` is Step 4's list on `lead` (the phones added through GDMS, per MAC,
  with their progress), so the extensions are at **`GET /tenants/{id}/phones/ext?site=`**, as the web's addresses are (`phones`,
  `phones/ext/:extension`); then `GET …/phones/ext/{extension}`, `POST …/check` and `PUT …/expect` (`{expect: auto | yes | no}`).
  `app/main.py` mounts this router before Step 4's, whose `/phones/{phone_id}` would otherwise take `/phones/ext` (a 422); a test holds
  it. All four are `require(…, sites=True)`, in `test_site_scope.SITE_AWARE`, and the two GETs in `test_tenants.py`'s walk. An
  extension is found in the published document (`rules.expected_endpoints`, so one published since the monitor's last read is listed,
  "Live phone status isn't available yet."), at a site where the person holds the route's capability; anywhere else is 404
  `no_extension`, another organization's 404, a plain user 403.
- **Two sources** (§3.6). The verdict is `rules.phone_verdict`'s, given GDMS's word for the extension's phones: Step 4's `phone` rows on
  the user at the extension's own site (by the user's key, which a renumbering keeps; Step 4 adds a phone on a user at the same site, so
  one left at another site after its user moved is on neither the Phones page's row nor the extension's page; a door station is never
  one), counted when Photon's GDMS account is connected (`gdms_connection`), the phone is `ready`, GDMS was read within `GDMS_STALE_S`
  (900 s, three of Step 4's reads of a settled phone) **and the read came at least `GDMS_SETTLE_S` (600 s, two such reads) after the
  engine last saw a phone come or go on the extension** (`settled_after`: its endpoint's `state_since`; none for an extension no phone
  has ever used, whose state changed only on paper); the best of online, abnormal and offline (one phone online is enough for calls).
  Otherwise the engine's alone. The settle time exists because GDMS notices a phone go or come by its own heartbeat: without it, a read
  taken before a pulled cable made every cable pull, and every site outage, a "setup problem" for up to 15 minutes while the Dashboard
  said offline, and a phone that had just booted read "Grandstream's cloud can't reach it". 600 s is an estimate until GDMS's own
  detection time is measured (§5). **A site in outage stays the site's** whatever GDMS says (§3.1: one outage, never a setup problem per
  phone, even when GDMS still reads the phones online long after, as when the route to the engine breaks but not the internet); a
  `phone_or_site` drop does not, since a GDMS "online" read after the drop settled is what tells the phone from the site. The
  Grandstream column says `not_connected` ("Not connected yet", neutral gray), `no_phone`, `adding`, `removing`, `failed`, `online`,
  `abnormal`, `offline`, `missing` (not in GDMS), `unknown`, `earlier` ("Not checked since the change", with when it was read) or `stale`
  (with when it was last read); each of Step 4's phones on the page says the same. The Dashboard's card stays the engine's alone (WP6: its
  `sources.gdms` "connected" says each phone's status is on the Phones page). **`providers.DeskProvider` still gives nothing**: the
  feed's `phones[]` stays door stations only (§3.11), and whether Step 4's records join it is WP10's and Step 4's to decide; the phone
  level joins them itself.
- **The verdict while the snapshot can't be shown** is the pane's one sentence (`pane.view`: not read yet, stale, the engine down,
  PhotonVox blind), and an expected extension no phone has used reads `pane.NEVER_WORDS` when its verdict is offline, as on the
  Dashboard (GDMS reading its phone online keeps the setup problem's own words); one expected and then set back to not monitored reads
  "no phone yet" (the rules keep it `offline`). **An extension set to "not monitored"** that is not working is neutral, never red: it
  never raises a problem, and the line counts it as not monitored. Rows are the worst first (offline and site offline, a setup problem,
  being checked, working by tone, then the not-monitored ones that are not working, the app only, no phone yet), then by extension, so
  the red rows at the top are the line's offline count. The page's line is the Dashboard card's counts (`pane.phones`), so the two
  pages agree.
- **Devices.** Every device the engine listed at the monitor's last read, by class: desk phone, door station, softphone, the PhotonVox
  app (listed beside the desk phone, never counted as one), an unrecognized device (named by its scrubbed User-Agent, the only device
  whose User-Agent leaves the API); a class the web does not know yet is a generic "Device" row. Each has its model, firmware, profile,
  when it must register again, and its pings in words: "Registered (this engine doesn't ping it)" where its profile is not one of the
  instance's `pinging_profiles` (decision 4; read as the system, only the names), else the three-way `ping` or vox-agent 0.1.0's flag.
- **An extension's page** has its problems as the Dashboard says them (its own and its site's outage, with each person's actions from
  WP7's `alerts.decorate`: Acknowledge and Snooze are those buttons, so `actions_for`'s `acknowledge` is not drawn twice), its last 50
  state changes in words (`status_event`, read as the person), Step 4's phones on it, the expectation with who set it, and where calls go
  while it is offline (`offline_calls`: `pane.meanwhile`'s rules, said whether or not it is offline; a unit test holds the two level).
  **Departure:** §3.12's "a link to the site's `unreachable` setting" had nothing to link to (no page set it), so a site's setup (Sites,
  "Set up <site> for phones") now sets it ("While a user's phones are offline, calls to them go to their voicemail / go unanswered"),
  saved in the draft like the site's hours; the link goes to the site's home.
- **Actions.** `rules.actions_for` with the capabilities the person holds at the extension's site. Available without GDMS: Check now,
  the expectation, acknowledging, where calls go. Reboot, Re-provision and Factory reset are listed disabled with "Not available yet:
  PhotonVox can't reboot, re-provision or reset a phone through Grandstream GDMS." and Move with "Not available yet: moving a phone to
  another user isn't built." (§3.12's "arrives with Step 4" read wrong beside Step 4's own list and "Add phones": the reasons say what is
  missing). Step 4's GDMS client on `lead` adds, removes and reads phones but cannot reboot, re-provision, reset or move one, so
  `actions_for(gdms=False, enrollment=False)` stays right until those are built (then it passes `True` and the web needs the handler).
  The page says a shared reason once, under the buttons it explains.
- **Check now** asks the instance's vox-agent once through `service.connect_monitor` (the monitor's `MonitorAgent`, 10 s at most; its
  engine database is never connected to), after ending the request's transaction, and answers the extension's devices classed as the
  monitor classes them, whether a phone is connected, and nothing stored changes (tested: no `status_event`, the endpoint's row unchanged,
  no engine connection, the pane the same until the monitor's next read). A failed read answers `ok: false` with the failure's type name
  only. Throttled to `CHECKS_PER_MINUTE` (6) per organization, counted in the API process's memory (`app.throttle.Throttle`; one API
  process today); "not found" comes before the throttle, so another site's extension costs nothing. In a suspended organization it is
  refused like any POST (`tenant_ctx`'s read-only rule), though it changes nothing.
- **The expectation** (`PUT …/expect`) needs `vox.phone_system.build` at the extension's site (404 where the person does not hold it, as
  Step 4's phone routes; with today's roles viewing and building go together), 409 `not_listed_yet` until the monitor has listed the
  endpoint (0015's policy would refuse it), is written as the person under the phone system and the endpoint together (WP4), and is
  audited `endpoint.expect_set` with the extension, its kind, before and after. The monitor applies it at its next round (tested:
  "expected" opens the phone's "is expected, but no phone has connected to it yet" problem; "not monitored" closes it as not monitored).
  So §9 #8 (Hickory's "3 extensions without a phone") can be answered from each extension's page.
- **Web.** `components/Extensions.tsx` (the list: site tabs from `?site=`, the status said once when it can't be shown, the line, a row
  per extension with its verdict, "Phone system" and "Grandstream"), `pages/Phone.tsx` (`phones/ext/:extension`), `pages/Phones.tsx`
  (the extensions above Step 4's list, now "Added through Grandstream GDMS" and kept to the same site), the types in `api/monitor.ts`
  (`ExtensionRow`, `ExtensionDetail`, `CheckResult`, …). A plain user is told the pages aren't theirs and the API is asked nothing.
  The expectation's select says "Automatically", "Expected: a phone belongs here" and "Not monitored" (short enough to read closed at
  390 px; the hint under it says what the choice means for this extension).
  `Soon.MonitorPage` is gone (nothing routed to it since WP6), and `shared.test.tsx`'s list follows. `App.tsx` changes by two lines.
- **Tests.** `tests/unit/test_monitor_phone_level.py` (57: both sources and every Grandstream state, a GDMS reading from before the
  change (a cable pull, a boot, a site outage, and the outage with GDMS still online after it settled), an expected extension GDMS reads
  online, the not-monitored rows against the line, a phone at another site than its user's, the verdicts, every device class and ping,
  the rows' order, the page, the actions, the history's words against the rules' states and reasons, Check now's answers) and
  `tests/api/test_monitor_phones_api.py` (17, the real monitor with a scripted agent: before the first read, a cable pull first in the
  list, one site, the app beside the desk phone and an app-only extension, GDMS as the second source (a read from before a boot and
  before a cable pull, each the engine's word as on the Dashboard; a setup problem once the drop settled; stale; being added), a site
  outage of three phones with GDMS read before it and still online after it settled (the site's on every row, as the Dashboard), a phone
  at another site on neither page, an extension's page, who sees what and no staff row, the last 50 changes, a phone system not
  published, Check now (nothing stored, the throttle, a failed read), the expectation applied by the monitor (and "not monitored" then
  reading "no phone yet"), who may set it, the routes' order, nothing but Check now reading the engine). Web:
  `src/pages/phonelevel.test.tsx` (23: an app-device fixture, an unknown kind, disabled GDMS actions with their reason said once, a
  reading from before the change, a gray not-monitored row, Check now throttled, NotForYou for a user on both pages, …);
  `phones.test.tsx` and `flows.test.tsx` follow the page and the site setup.
- **The review** (2026-12-12) found the docs uncommitted, a GDMS reading from before the drop deciding the verdict (a pulled cable or a
  site outage read as a setup problem per phone while the Dashboard said offline), the two routes joining Step 4's phones differently,
  `NEVER_WORDS` hiding GDMS's setup problem, a not-monitored extension shown red at the top, reasons naming Step 4 as still to come, and
  the expectation's select cut off at 390 px; all are fixed as above. The `phones` and `phone-detail` screenshots were retaken at the
  three sizes and looked at.
- **Full run** (after the review, 2026-12-12): `VOX_TEST_DIR=/root/vox-test/wp8 VOX_TEST_PROJECT=photonvox-test-wp8 scripts/test-all.sh`
  all green: the API's pure tests 1732 passed (3 skipped), the agent 127, the simulator 17, A1's engine scripts 136, vox-gateway with its
  coverage gate, `@photonvox/calling` 1046 (statements 100%), the web's types and 573 tests within the coverage ratchet, and the API on
  LXC 800 2418 passed, 7 skipped, with every CRITICAL module at 100% line and branch (`app/monitor/phone_level.py` and
  `app/routes/extensions.py` among them). Before the review, the reviewer's run of the same code gave 2411 passed, 7 skipped.

### WP9: all customers and Platform
- `GET /monitor/customers`; `/platform/instances` with health, gateways, maintenance and the stock count.
- The alert emails that failed (§3.7 Sending, step 4: "shown on Platform"; WP7 lists them only in the staff daily summary): `alert_mail`
  rows with `status = 'failed'` from the last day, with their reason, on Platform.
- `Customers.tsx`, `Platform.tsx` and `InstancesPage`.

**Done when:**
- The tests show that:
  - an integrator sees only the organizations they can reach;
  - a line for a person limited to some sites covers only those sites;
  - demo organizations are labeled and left out of totals;
  - staff-only fields are absent for everyone else.
- The `customers-monitor` and `platform-instances` screenshots are taken at three sizes.

**As built (branch `s5/wp9`, on `lead` with WP1–WP8).** Where the build departs from §3.12 and the list above, the code is the spec for
WP10–WP11. No migration (the chain stays 0011 → 0017 → 0015 → 0016).
- **Two modules, as the pane is split.** `app/monitor/customers.py` is pure and CRITICAL (100% line and branch from
  `tests/unit/test_monitor_customers.py` alone): each organization's line and the totals. `app/routes/monitor.py` reads the rows and is
  CRITICAL too (100% from the API tests): it decides which organizations and sites each person's lines cover.
- **`GET /monitor/customers`** answers any signed-in person (PhotonVox's own web client: `current_person`) with one line per organization
  where they hold a live grant (not expired, the organization not removed) that allows `vox.phone_system.view` somewhere, for the sites where
  it does (`summary._reach`, as /v1/summary): a partner's technician gets every customer of the partner they hold a grant in, a person limited
  to some sites hears only of theirs (problems with no site, the engine's and the carrier's, reach everyone who views the phone system, as on
  the Dashboard), a plain user gets no line, another partner's customer is never there. **`?all=true`** is Photon staff's alone (anyone else
  403 `staff_only`): every organization not removed, each line covering the whole organization, with the staff-only fields; every organization
  in it where the staff member's own grant would not show them the whole line (no grant; a plain user's, with no view of the phone system; one
  limited to some sites: review) is recorded in that organization's audit log as `staff.viewed_monitor` on **every request**, the cached
  answer's too (as /v1/summary records a staff read of one organization), so Platform's Organizations tab reads it once and never polls it.
  Cached 30 s per person, question and reach (each organization, its sites and the person's grant there: a grant ended or narrowed is the next
  answer's, never up to 30 s later: review); the audit is written before the cache is looked at. **Read as the person** (`system_status`,
  `endpoint_status`, the customer problems, `status_event`, `phone_system`), so row-level security is the second line behind the reach (tested
  with a reach forged to name another organization, and another site: nothing of either is read); the engine's state (`instance_health`, staff's),
  the organizations' and sites' names and, for staff, the engines' names and when each was read are read as the system, and only what a line
  needs of them leaves the route (`reads.stored_many` gained `system=`: the rows as one session, `instance_health` as the other; /v1/summary
  still reads all as the system). Never the engine (tested with `service.connect` and `connect_monitor` refusing).
- **A line** (`customers.line`): `state` and `summary` are `pane.org_line`'s (the suite's home line, so the two agree); `view` is
  `pane.view`'s (null before the phone system is published); `phones` the Phones card's counts (`online`, `offline`, `unknown`, `total`,
  `no_phone`; the first three null, never 0, while the snapshot can't be shown; the whole field null before publishing); **`calling`** (§3.12's
  "outside calling") is `down` while the organization's customer `trunk_trouble` is open and not back to normal, `ok` while the snapshot can be
  shown, else `unknown` (null before publishing): one carrier gateway of two down is failed over and never reaches it (decision 7);
  `problems` are `pane.troubles`' rows (the most urgent first; cleared ones last) cut to `id, kind, severity, whose, words, since, site_name,
  cleared_at`, and `open` counts those not back to normal; `sites` the line's per-site words; **`last_change`** (§3.12's "the last change") is
  the latest `status_event` of a phone or a site at those sites, in words ("Main office: Lost its connection", "Pat Pastor (101): Offline: not
  answering pings", `phone_level.event_words` for a phone); a site's change made in the same read as its phones' is the one said (it sums them
  up); every organization's in one statement, a LATERAL index read each (review; it was one query per organization). An engine's or a
  gateway's change has no organization and never reaches a line. Also `access` (the person's own role, source and scope; null for staff with
  no grant there), `demo`, `status`, `slug` and `phone_system {status, version}`.
- **Order and totals** (`customers.answer`): down, attention, unknown (PhotonVox can't tell yet, or no phone system), ok; within a state the
  most open problems first, then by name; the demo organization last. `totals` leaves the demo out (`demo` counts how many were left out):
  `organizations`, `phone_systems`, `down`, `attention`, `problems` (open), `online`/`total` (over the lines whose phones can be seen; null when
  none can), and `state`/`summary` as `pane.across` says them across organizations (the suite's home line's own sentence).
- **Staff-only fields** (`?all=true` only): `instance` (`{id, name, state, lag_s}`: the engine the phone system runs on, its state as the
  monitor last judged it, and how long ago it read the engine, null never; a stopped monitor leaves that state as it was, so the age says so:
  review) and `carrier` (`system_status.carrier`: the carrier gateways' own state, `up | some_down | down`, with since). Absent from every
  other answer (tested for an integrator, a whole-organization admin, a site-limited admin and an owner), and no staff problem (an engine's, an
  upstream's, PhotonVox unable to see) is ever in a line, staff's included: those are on the Instances tab.
- **`/platform/instances` stays a list** (a wrapper object would change every caller). Each engine gains `health` (`instance_health` as the
  monitor last wrote it: state and since, `collected_at`, **`lag_s`**: how long ago it was read, the collector's lag for that engine; `agent_ok`,
  `error`, `agent_version`, `operations`, `freeswitch`, `uptime_s`, `registrations`, `calls`, `profiles`; null before the first read),
  `monitor` (`MonitorSettings` with its defaults: pinging, trunk, app and required profiles, `live_every_s`, and `own_login`: whether
  `photonvox_ro` is sealed for it), `gateways` (each carrier key of the instance, PhotonVox's upstreams by `upstreams.gateway_uuid` and the
  engine's own gateways, with the monitor's last read of it: profile, state, status, the rules' `down` after two reads and since; then any other
  gateway the engine reported, with no key), `phone_systems` (`{total, published}`) and `problems` (Photon staff's open problems on the engine:
  words, since, back to normal, when staff were told). **The stock count is per carrier** (`gateways[].stock`: numbers assigned to no
  organization whose `carrier` is that key), since numbers are held per carrier; the installation's total is on `/platform/monitor`. Read as
  the person: all of it is privileged.
- **`GET /platform/monitor`** (added; staff only): the monitor's own health (decision 9) is the installation's, not an engine's, so it has a
  route of its own: `monitor_state` read as the system (it is `SYSTEM_ONLY`), `state` `running` while the last pass is younger than the
  watchdog's `STALE_AFTER` (5 minutes), `stopped` after, `never` with no row; `last_cycle_at`, `last_usage_at`, `host`, `lag_s`. Then `alerts`
  (`MONITOR_ALERTS` and whether `OPS_ALERT_EMAIL` is set), **`failed_mails`** (WP7's hand-over: `alert_mail` rows with `status = 'failed'`
  created in the last day, newest first, with the organization's name (null for staff's and for one covering several organizations), the
  address, subject, reason, tries and whether it told of 911), `stock` (`{total, by_carrier}`) and `fraud_breaker` (not built: "Planned for
  Step 2: a daily spend limit per organization that stops outside calls (never 911).", ARCHITECTURE decision 17).
- **Web.** `components/CustomerLine.tsx` lays a line out as cells, shared by both lists (the words are the server's). `pages/Customers.tsx`:
  the totals line, then Customer (with the person's access under the name, Demo and Restricted badges), Status (the line's state as a word and
  color, then its sentence; before publishing the sentence alone), Phones (online, then the offline ones in red and those being checked),
  Outside calls, Problems (the most urgent in its words, "and N more"), Last change and an "Open" button whose accessible name stays "Open
  <name>"; the lines' order, then any customer with no line ("Your role there doesn't include its status"); asked again every 30 s while
  visible. `pages/Platform.tsx`: the same columns plus Engine (its name and state: Working, Broken, Can't see it, Not read yet; then "Not
  read for N minutes" once the monitor has not read it for 5, as the Instances card says, one `ENGINE_LATE_S` for both: review), the plan,
  region and other products under the name, one carrier gateway of two down said after "Working" in Outside calls. `pages/Instances.tsx`
  replaces `Soon.InstancesPage` (and `shared.test.tsx`'s row): the monitor's card (its state, last pass, host, usage figures, the alert mode,
  `OPS_ALERT_EMAIL` missing, the stock by carrier, the fraud breaker not built), the alert emails that failed in the last day, and a card per
  engine (its state, when read, late after 5 minutes, FreeSWITCH and its uptime, vox-agent and its operations, load, profiles, pinging, how the
  monitor reads it, phone systems, the carrier gateways with their stock, staff's open problems, and the maintenance window: start one for 1,
  4, 12 or 24 hours, or end it, through WP7's route). Asked again every 30 s while visible (staff's own data: no audit). `App.tsx` changes by
  two lines. **The GDMS tab** says §3.12's "Not connected yet", planned for Step 4 (`NotYet` takes its badge's words: review); making it
  real from Step 4's `GET /platform/gdms`, which exists on `lead`, is Step 4's (or WP11's, as the lead assigns it). **Not changed:** the
  Upstreams tab (the upstreams' state per instance is on Instances; the tab's own job, their order
  per call class, is Step 3's).
- **Screenshots** (`SHOT_PORT=5219`): `customers-monitor` (a partner's technician: a site down, outside calls failing, phones that can't be
  seen, all working, the demo), `platform-orgs` (now with every line) and `platform-instances` (the live engine with an upstream down and a
  maintenance window, the simulated one, one failed email), from `web/scripts/fixtures/customers.mjs`, at 1440×900, 820×1180 and 390×844, no
  horizontal scroll, looked at. Looking at them moved the person's access and the organization's plan under its name, put the phones' counts on
  two lines and the Open button's name out of sight, and stopped the fraud breaker saying "not built" twice. The review found two lines the
  server never says: Elm Street Dental, its outside calls failing, read "Needs a look" (`trunk_trouble` is in `pane.DOWN_KINDS`: down), and
  `customers-tech`'s totals counted four organizations beside three customers. The totals are now worked out from the lines (`totalsOf`, as
  `customers.answer` and `pane.across` make them) and the default technician has its own three lines (`CUST.tech`); re-shot
  (`SHOT_PORT=5219`) and looked at. **Fixed in passing:** `screenshots.mjs`'s staff identity lacked `is_staff`, so every Platform shot
  (`platform-orgs`, `platform-gdms`, `platform-911`) had shown the organization's home instead.
- **Tests.** `tests/unit/test_monitor_customers.py` (10: every field of a line, a site outage, a person limited to one site, outside calls
  from the customer's problem only, before the monitor reads and before publishing, the engine down and blind, the last change's words for
  every site state, the staff-only fields, the order and the totals with the demo out). `tests/api/test_monitor_customers_api.py` (17, the real
  monitor with a scripted agent: who sees which organizations (a technician of a partner, an owner of each, another partner's customer, a
  stranger, plain users, staff without asking for all), an ended grant and a removed organization, a site-limited admin's line, the demo
  labeled and out of the totals, problems first with outside calls down, the staff-only fields absent for everyone else and every staff view
  audited, staff problems never in a line (a silent agent: `monitoring_blind` on Instances only), staff with a grant everywhere or no
  organization at all, row-level security under a forged reach, the cache and no engine read, `/platform/instances` and `/platform/monitor`
  with failed emails, an engine not read yet and gateways that are not PhotonVox's, 403 for everyone but staff; and the review's four, each failing on the route
  before it: a grant revoked or narrowed within the cache, staff holding a plain user's or a site-limited grant audited, the engine's age once
  the monitor stops, every last change in one statement). Web:
  `src/pages/customers.test.tsx` (23; the Engine column's "Not read for" added in review); `pages.test.tsx` follows the moved access text and
  the new routes; `shared.test.tsx` holds the GDMS tab to §3.12's words.
- **Runs** (2026-12-12): on LXC 800 as `VOX_TEST_PROJECT=photonvox-test-wp9`, `VOX_TEST_DIR=/root/vox-test/wp9`, `COVERAGE=1
  scripts/remote-test.sh`: 2441 passed, 7 skipped; every CRITICAL module (33) at 100% line and branch, `app/monitor/customers.py` and
  `app/routes/monitor.py` among them; `app/routes/platform.py` and `app/monitor/reads.py` at 100%; 99% in all. (The first full run found the
  cache's clean-up untested: the test had cleared the cache before the request meant to clean it; fixed, then the run above.) The API unit
  tests on the runner: 1742 passed, 3 skipped. Web: `make test-web` (tsc, then 609 tests) and `npx vitest run --coverage` at 99 / 93.8 /
  98.55 / 99.49 (statements, branches, functions, lines) against 98 / 88 / 85 / 98, nothing lowered. **After the review** (2026-12-12): the
  same `COVERAGE=1 scripts/remote-test.sh` run, 2445 passed, 7 skipped, every CRITICAL module (33) at 100% line and branch
  (`app/routes/monitor.py` and `app/monitor/customers.py` among them), `app/routes/platform.py` and `app/monitor/reads.py` at 100%, 99% in all;
  the review's four API tests run first against the route before it (all four failed) and after (17 passed); the API unit tests on the
  runner 1742 passed, 3 skipped (`test_monitor_customers.py` alone: `customers.py` 100% line and branch); `make test-web` (tsc, then 609
  tests) and `npx vitest run --coverage` at 99 / 93.8 / 98.55 / 99.49, nothing lowered; `customers-tech`, `customers-monitor`,
  `platform-orgs`, `platform-gdms`, `platform-instances` and `platform-911` re-shot at three sizes, no horizontal scroll.

### WP10: the Console feed and its token (**deploy checkpoint C**)
- Generalize `entry_tenant()` into `token_tenant(scope, label)` in a new `app/tokens.py`, which joins CRITICAL. `entry_tenant` is kept as an
  alias.
- Add `console = APIRouter(prefix="/integrations/console/v1")`, mounted in `app/main.py`.
- Copy the entry-token routes into `/tenants/{id}/integrations/console-tokens`, with `vox.console.manage`, `vox:read` and the prefix
  `pvx_console_`.
- Build the feed with a pure `feed_document(snapshots…)`, separate from its route.

**Done when** these pass on LXC 800:
- the answer validates against the schema, and `points.py` maps it;
- 401 for a missing, unknown or revoked token, or a removed organization;
- 403 for a `vox:entry` token on the console routes, and for a `vox:read` token on the entry routes;
- organization A's token never sees B;
- `consoleTenantId == organization.id`;
- stale snapshots give nulls, never false or 0;
- 429 past the throttle;
- the first use each day is audited;
- `connect` is never called.

The `settings-console` screenshot is taken at three sizes.

**As built (branch `s5/wp10`, on `s5/wp9`).** Where the build departs from §3.11, §3.12 and the list above, the code is the spec for WP11
and PhotonConsole's side. No migration (the chain stays 0011 → 0017 → 0015 → 0016).
- **Three CRITICAL modules.** `app/tokens.py` holds every product's integration tokens: a `Kind` (path, capability, scope, prefix,
  product) with `ENTRY` and `CONSOLE`; `kind_routes(router, kind)` gives the organization's list, make and revoke routes for one kind;
  `token_caller(kind)` and `token_tenant(kind)` are the dependency. The plan's `token_tenant(scope, label)` takes the `Kind` instead (the
  routes share it), `integrations.entry_tenant` is `token_tenant(ENTRY)`, and the refusal of another scope reads "This token is not for
  <product>". `app/monitor/feed.py` is the pure `document(org, system, timezone, now)` (100% line and branch from
  `tests/unit/test_console_feed.py` alone). `app/routes/console.py` reads the rows (100% from the API tests).
- **The routes.** `/tenants/{id}/integrations/console-tokens` (GET, POST, DELETE `/{token_id}`): `vox.console.manage`,
  organization-wide (a person limited to some sites is refused; `test_site_scope.py`'s walk), scope `vox:read`, prefix `pvx_console_`,
  default label "PhotonConsole". A token of one kind is neither listed nor revoked through the other's path. `GET
  /integrations/console/v1/phone-systems` (`console.router`; `main.py` mounts it with `console.manage`, two lines).
- **Served from the stored rows, as the system** (the caller is a token, not a person): `system_status`, `endpoint_status`, the
  organization's open customer problems and `instance_health`, through `reads.build` as the Dashboard reads them; the published document's
  users and doors (`rules.expected_endpoints`); the sites (the directory copy); the instance's carrier gateways and routing. Nothing takes
  `get_connect` (tested with `service.connect`, `connect_monitor` and `get_connect` refusing).
- **The sources** (§3.11, `check.py`):
  - `engine` is `ok` while the latest `live` read answered, its registration figures and calls were stored, and it is at most 60 s old at
    `generatedAt`; `stale` when older (`collectedAt` that read); `unavailable` when the latest read failed (`collectedAt` the last good one,
    from `system_status.rules_state`) or there never was one (null). The pane's `engine_down` keeps the source ok (its registrations were
    read), but every verdict reads `unknown` since the engine's trouble began and every site's offline count and outage are null. A blind
    instance whose `live` still reads shows its phones as read (the pane's rule).
  - `usage` is `ok` while the figures for the timezone asked for are at most 600 s old and the latest attempt did not fail; `stale` after;
    `unavailable` when it failed (`collectedAt` the last good figures) or the timezone was never worked out (null: a sixth timezone and
    beyond, `collector.TIMEZONES_MAX`).
  - `gdms` reads `not_connected`. WP8 left "whether Step 4's records join `phones[]`" to WP10 and Step 4: they do not join yet
    (`providers.DeskProvider` still gives nothing), so `phones[]` stays door stations only and no GDMS figure reaches the feed until Step 4
    puts desk phones there under their own ids.
  - `generatedAt` is the request's time, or the latest `collectedAt` when that is later (the monitor's clock and the API's, one host), so
    no source ever reads as read after its document.
- **The document.**
  - `extensions[]`: the published document's users and doors (their kind and site; `monitored` from the endpoint; one published since the
    monitor's last read, or under a key the monitor still holds as removed, reads `unknown` and not monitored), every `v_extensions` row as
    last read (listed whatever the usage source's state, `enabled` only while it is ok), and, while the engine is ok, any other extension
    with a registration (kind `other`). In number order; one the schema cannot hold (empty, over 64 characters, a control character) is left
    out, and a user comes before a door sharing its number. `registered` and `registrations` are `system_status.registrations` (no entry:
    false and zeros).
  - The verdict is `rules.phone_verdict` with the site's state (`pane.site_state`) and no GDMS, `since` the endpoint's `state_since`. While
    the engine is not ok: `unknown`, since the endpoint's own unknown since, else the start of the run of failed reads, else the latest read.
  - `phones[]`: `providers.phones(…, FEED_KINDS)` (door stations), each with the published document's extension, name and site, its id
    the endpoint id's 32 hex digits, `registered` and `verdict` its extension's, `lastSeenAt` the endpoint's.
  - `sites[]`: every site named by an extension, a phone **or a problem** (departure: the schema said "an extension or a phone", but a
    rejected 911 address's site may have no extension yet, and `check.py` needs every problem's site listed), the document's order first.
    `phonesTotal` is `rules.site_members`. `phonesOffline` and `outage` are null unless the engine is ok, the pane's view is ok and the
    rules do not hold the site `unknown`. `outage` is the rules' state `outage` (`phonesOffline` then `phonesTotal`: a phone kept up only by
    an unrecognized second device counts as down, as the site rule counts it), told only beside its `site_offline` problem; stored rows
    that say outage without it read null (not known).
  - `problems[]`: the customer audience and the schema's codes, worst first then the oldest, cleared ones (inside `RECOVER_AFTER`)
    included; words without an address (classify's patterns) and with outside numbers to their last four digits (`alerts.mask_numbers`),
    at most 300 characters; a 933 call is `info`.
  - `trunks[]`: with usage ok, the trunks its figures were worked out for; otherwise the instance's carrier gateways now
    (`collector.gateway_ids`) with null figures. A row without a valid key or gateway uuid is left out. Named "PhotonVox Trunking" for the
    only one or the first the routing names (`national` first), "PhotonVox Trunking (<key>)" for the others, as the two-timezones sample
    names them. `channelsInUse` is `system_status.trunk_channels` while the engine is ok.
  - `phoneSystems` holds the organization's phone system whatever its state (before publishing: status `new`, only its trunks listed), and
    is empty without one.
- **The timezone.** Any active site's timezone that the zone database knows and the schema's pattern allows; the default is the first of
  `collector.site_timezones` (the published document's sites first) among them, else UTC. Another is a 400 naming them.
- **Cache and limit.** Cached 15 s per organization and timezone in the process (`console._cache`; stale entries dropped on the next
  miss); at most 30 answers a minute per token (`console.feed_throttle`, `app.throttle.Throttle`), cached ones counted: 429 with
  `Retry-After: 30`. `Cache-Control: no-store` on 200, 400 and 429. Both are per API process (one today).
- **The contract, where code reality differed** (`schema.json`, `README.md`): `emergency_route_down` joins the problem codes (WP1's
  customer kind, which the schema lacked); severity `info` is a 933 call; `sites[]` also names a problem's site; the two-timezones sample's
  extension 101, used only by a softphone, reads `app_only` as the rules say it (`no_phone` before), in the sample and its two invalid
  copies. The README says how the route is tested and refuses.
- **PhotonConsole's side is a proposal file only:** `contract/console-feed/README.md`, "PhotonConsole's side" (§8 refined with what was built:
  every answer and what PhotonConsole does about it, the poller's timezone and cadence, the trunk names, the questions for Connor; the
  PhotonConsole facts read, read only, from branch `photonconsole` at 9c41c68). Nothing in `~/projects/photon` was changed. WP11 still
  owes §8's copy into the README (it can point to the proposal).
- **Web.** `components/TokenPanel.tsx` is factored out of `pages/Entry.tsx` (which keeps its words and tests); `pages/Console.tsx`
  replaces `Soon.ConsolePage` (and its row in `shared.test.tsx`): what PhotonConsole reads, that it only reads and never sees a full
  number or an address, that Photon sets up PhotonConsole's side for now (§8, GATE 5) with the address to give, then the tokens. A token
  and the address wrap anywhere (`.pv-secret`), so nothing scrolls sideways at 390 px. `types.ts` names the token `IntegrationToken`
  (`EntryToken` kept). `App.tsx` changes by two lines. `screenshots.mjs`: a fixture may name its method (`"POST /path"`), so a page that
  makes something can be shot after the click (`web/scripts/fixtures/console.mjs`).
- **Tests.** `tests/unit/test_console_feed.py` (20, 27 cases; `feed.py` at 100% line and branch from it alone): **the contract's four
  samples are each made, exactly, from the stored readings they describe**; the feed's constants are the schema's, `check.py`'s and
  `points.py`'s; `with-door`'s legacy keys equal its golden file; nothing known before the monitor reads; no phone system; the engine `ok`
  up to 60 s and `stale` after, a failed read `unavailable` since the run began, a good read without its figures not ok; usage at 600 s,
  601 s and after a failure; a timezone never worked out; `generatedAt` never before its data; an outage only beside its problem; a held
  site null with the engine seen; the engine reporting itself broken; a problem's site with no phones; problems worst first with no address
  and no full number, 933 as `info`, staff's and unknown kinds left out; the extension list (late, re-added, clashing, unholdable); a blind
  instance; trunks' keys, gateway ids, names and channels; names. `tests/api/test_console_feed_api.py` (14, LXC 800, the real monitor with
  a scripted agent, a fake clock and FusionPBX's tables; every answer validated against `schema.json` and `check.py`, `check_linked`, and
  mapped by `points.py`): the console tokens made, listed and revoked (shown once, each product's apart, audited); 401 for none, an
  unknown, a revoked or a person's sign-in token and for a removed organization; 403 for PhotonEntry's token here and this one on both of
  PhotonEntry's routes; the first use each day audited; 429 past the limit, per token; the feed through the monitor (the legacy keys, the
  door's `phone_<id>_registered`, HTC's channels from the `htc` profile, a cable pull false at once with its problem, new mode's false);
  a site outage; stale readings null, never false or 0, for the engine and then the usage; a silent agent `unavailable` with no customer
  problem; organization A's token never sees B; the timezone (the main site's, another site's windows, 400 for any other); the 15 s cache;
  the engine never read; before publishing and with no phone system, and sites whose timezone cannot be named. `test_tenants.py` walks the
  console-token list (isolation, a token needed); `test_site_scope.py` holds its routes organization-wide. Web:
  `src/pages/console.test.tsx` (5: the Settings tab for admins and owners only, what the page says and the address, making a token
  shown once and revoking with its own words, a cancelled revoke, a refusal); `entry.test.tsx` unchanged on the shared panel.
- **Runs** (2026-12-12): on LXC 800 as `VOX_TEST_PROJECT=photonvox-test-wp10`, `VOX_TEST_DIR=/root/vox-test/wp10`, `COVERAGE=1
  scripts/remote-test.sh`: 2488 passed, 7 skipped; every CRITICAL module (36) at 100% line and branch, `app/tokens.py`,
  `app/monitor/feed.py` and `app/routes/console.py` among them; 99% in all (`routes/integrations.py` at 98%: a door without its SIP
  secret yet, untested before WP10 too). The contract tests on the runner (`test_console_feed_contract.py` and `test_console_feed.py`):
  119 passed; the API unit tests 1769 passed, 3 skipped. Web: `make test-web` (tsc, then 613 tests) and `npx vitest run --coverage` at
  99.05 / 93.85 / 98.55 / 99.5 (statements, branches, functions, lines) against 98 / 88 / 85 / 98, nothing lowered. Screenshots
  (`SHOT_PORT=5231 node scripts/screenshots.mjs settings-console`): `settings-console` and `settings-console-made` at 1440×900, 820×1180
  and 390×844, no horizontal scroll, looked at; the made token's card was tightened and "every minute or so" (PhotonConsole's cadence,
  not PhotonVox's to promise) dropped after looking.
- **After the review (2026-12-12).** Fixed, each with a test that fails on the code before it:
  - **A site's outage only while it holds for the site's phones now.** The stored state is the monitor's last round, but the members are
    counted from the published document read at request time: a version published since the round that moved or removed one of an
    outage's phones gave `outage` true at a one-phone site, which `check.py` refuses. `outage` is now told only while all of at least 2
    of the site's phones are still down (one kept up only by an unrecognized second device counts as down); otherwise null until the next
    round.
  - **Names masked as messages are** (`feed.name()`): the organization's, a site's and a door's label. The document's Label allows dots
    and digits, so "Intercom 192.168.1.50" or "Gate (call 570-555-0100)" made a document `check.py` refuses and broke the Settings page's
    "never sees a caller's full number or a phone's address". The contract README says so for names too.
  - **The answer cache under a lock** (`console._cached`, `_keep`): the route runs in FastAPI's threadpool, and dropping stale answers
    while another thread kept its own raised "dictionary changed size during iteration" (or KeyError): a 500 for that poll
    (`tests/unit/test_console_route.py`, 8 threads, failed every run without the lock). `app.throttle.Throttle` has the same unlocked
    sweep; it is house-wide, used by A1's pairing routes, and left to the lead.
  - **New mode writes no `ext_*` false while an extension's verdict is `unknown`** (`points.py`, WP2's mapper): during an engine hold
    (FreeSWITCH restarts, every registration collapses, the engine source stays ok, the rules hold the sites) new mode wrote false for
    every monitored extension, the false alarm the hold exists to prevent. No golden file changes (no sample holds an extension unknown
    with the engine seen); the replay is tested in the contract tests and through `feed.document`. The proposal's 7c says so.
  - **Found beside it: a door station's `phone_<id>_registered` false**, written in both modes during the same hold, is now written only
    while its verdict is known (a registration that answered is still true).
  - **Words:** `console.py`'s docstring says `no-store` is on the 200, 400 and 429 only (the token's 401 and 403 come from `tokens.py`,
    FastAPI's 422 without it), as this note already said; DEV.md's screenshot row gives the fixture lookup's method-first order, and its
    WP10 row points to the README's new "Checking one answer by hand" snippet (neither `check.py` nor `points.py` has a command).
  - **Found by the reruns: the default timezone.** It was the first of the published document's sites, but the document is stored as
    JSONB, which keeps an object's keys by length then bytes, so the "main site" was whichever site id sorted first, and
    `test_the_timezone_is_one_of_the_organizations_sites_and_sets_the_windows` failed about one run in two with the test world's random
    ids. The default is now the timezone most of the published document's users and doors are in (`console._main`; a tie goes to
    `collector.site_timezones`' order, UTC when no site has one the feed can name). The document's sites in `sites[]` keep their stored
    order (by site id), as the README now says. `tests/unit/test_console_route.py` holds the cache and the default; the API test swaps
    the two sites' timezones.
  - **Runs** (2026-12-12, on the final tree): LXC 800 as `VOX_TEST_PROJECT=photonvox-test-wp10`, `VOX_TEST_DIR=/root/vox-test/wp10`,
    `COVERAGE=1 scripts/remote-test.sh`: 2495 passed, 7 skipped; all 36 CRITICAL modules at 100% line and branch; 99% in all
    (`routes/integrations.py` still 98%). Earlier reruns: one failed only on the cache test's freshness assertion (fixed: an answer gone
    stale stays until the next is kept), one passed, one failed only on the default timezone (above). On the runner: the API unit tests
    1776 passed, 3 skipped (three runs in a row); the contract, feed and route tests 126 passed; `feed.py` at 100% line and branch from
    `test_console_feed.py` alone. Web unchanged: `make test-web` (tsc, then 613 tests) and `npx vitest run --coverage` at 99.05 / 93.85 /
    98.55 / 99.5; `settings-console` and `settings-console-made` shot again at the three sizes (`SHOT_PORT=5231`) and looked at, no
    horizontal scroll.
- **For the lead or Connor.** Deploy checkpoint C is this package with no migration and no new service (§9 #1). GATE 5 and §9 7c, 7d and
  7g are listed in the proposal's §3. HUEPC's token is made in PhotonVox under Settings → PhotonConsole connection once checkpoint C is
  deployed.

### WP11: docs and the full run
- **ARCHITECTURE §14:**
  - the two kept keys;
  - the null rule;
  - who is told what;
  - the timings;
  - the pinging gate;
  - the A1 convention;
  - extensions without a phone.
- **BUILD-GUIDE:**
  - the status table: the live agent is eccbea08 with `live` since 2026-12-10;
  - §5's Step 5 row (§3.9's mapping);
  - §7's CRITICAL list.
- **DEPLOY.md:** the checkpoints A, B and C, with their steps, settings, the new service and the way back. **Written, not run.**
- **DEV.md:** ports and the test project.
- **ENGINE.md:** what staging's pinging and agent are, after §6.
- A BUILD-LOG entry.

**Done when:** `VOX_TEST_PROJECT=photonvox-test-s5 scripts/test-all.sh` is all green (inventory, API pure, agent, simulator, web types, web
coverage, and the API on LXC 800 with the critical check), and every changed page has been looked at in three sizes.

**As built (branch `s5/wp11`, on `lead` with WP1-WP10).** Where the build departs from the list above:
- **Docs brought to as built:** ARCHITECTURE §14 (the four levels as built, collected once and read from storage, extensions without a
  phone, which registrations are a phone, the A1 convention, the pinging gate, the timings, who is told what, the null rule, the two kept
  keys `registered_extension_count` and `total_extension_count`); BUILD-GUIDE (the status table: the live agent eccbea08 with `live` since
  2026-12-10, Step 5 built and not deployed; §5's Step 5 tables as built; Step 5's status under its done-when; §7's CRITICAL list);
  DEPLOY.md (Step 5's checkpoints A, B and C with their steps, settings, the new service and each way back, written and not run; what the
  next deploy changes: 0015 and 0016, the `monitor` service, `OPS_ALERT_EMAIL`, `MONITOR_ALERTS` off by default; the runbook's step 3, P1
  and the chain with 0016; steps 9 and P6 install the repository's agent, 0.5.0 once `lead` is merged); OPERATIONS.md (§11, the monitor and
  alerts as they run; §3's settings; §5); DEV.md (Step 5's ports and test projects; the staging helpers); `.env.example` (the monitoring and
  alert settings by name); `contract/console-feed/README.md` (§8's change, as its copy of
  record). This plan's and `rules.py`'s and `classify.py`'s "agent 0.2.0" now say 0.3.0 or later (WP3 as built). **Not here:** ENGINE.md
  (what staging pings and runs is recorded after §6, by the lead: STEP5-STAGING S10) and the BUILD-LOG entry (the lead's, with §6).
- **WP10's hand-off, the throttle** (`app/throttle.Throttle`, used by pairing, enrollment, the feed, Check now, door calls, the
  directory's notices and sign-in's resolve, all in FastAPI's threadpool): each `allow()` holds one lock from reading the clock to recording
  the hit, the sweep included. `tests/unit/test_throttle.py`: new keys from 8 threads while the sweep runs, one key from 8 threads as its
  hits age out, and two threads at once on a key with one hit aged out and one in the window (a deque that hands the interpreter over
  between reading the oldest hit and dropping it). On the code before, all three failed on every run ("dictionary changed size during
  iteration"; both requests let through past the limit).
- **WP9's hand-off, `/v1/summary`'s line across organizations** was cached 30 s on `("person", id)`: it is now keyed on the person and,
  for each organization they reach, `summary._reach` (as `/monitor/customers`). `tests/api/test_monitor_pane_api.py`: within the cache, a
  technician's grant revoked, an admin narrowed to one site and a site admin lowered to a plain user each get what they may see now; an
  owner whose reach did not change still gets the cached answer. On the person-only key it failed (the revoked technician heard "5 of 5
  phones online across 2 organizations").
- **Found beside it and fixed:** `summary._cached` and `monitor._cached` (WP9) swept their caches unlocked, the race WP10's review fixed in
  the feed's: both now keep and drop answers under a lock (the answer still built outside it). `tests/unit/test_route_caches.py` failed on
  every run before (RuntimeError or KeyError) and passes now.
- **The staging verification, prepared and never run** (no host but LXC 800's test projects touched): docs/STEP5-STAGING.md, S1-S10
  command by command. Its helpers, each tested: `scripts/dev-stack.sh seed-s5` (`api/scripts/dev_s5_seed.py`: "Step 5 test (dev)",
  s5.vox.test, unit and API tests), `engine/staging/step5/` (`phones.sh`, `monitor.yml`, `records.sql`, `usage_check.py`;
  `engine/tests/test_step5_staging.py`). Where code reality differs from §6: staging's `internal` already has FusionPBX's
  `all-reg-options-ping` on (SPIKES §2e), so S3 shortens the interval (`ping-mean-interval`, by rescan; S5's measured time shows whether
  the rescan applied it); staging runs vox-agent 0.5.0 since GATE A1, so S4 is a read; S5's organization uses the dev stack's existing,
  non-simulated staging instance (not a second record; its mail runs either way); site B's phones are 321 and 322 (311 is a service
  number, which validation refused); the phones sit on the demo simulator's routed network, so CT 610 needs no new route; S7 stops the
  agent for 4 minutes (`BLIND_AFTER_S` is 180 s); S8's 911 record gives two emails (the owner's and Photon staff's copy, WP7); the
  per-phone alert is tried off before on, and S6's 45-second blip before the long outage, so no re-announcement hold passes a test by itself.
- **The review's fixes** (2026-12-12; each departure is also said in STEP5-STAGING where it happens):
  - **S3 sets `staging`, not `demo-sim`:** `demo-sim` is production's instance, and the dev stack's demo was removed before the demo moved
    to production (DEPLOY 2026-12-10). Production's `demo-sim` gets `pinging=internal` only in DEPLOY.md's checkpoint A, after S10 keeps
    staging's pinging (Connor's go; undo `pinging=`): until then production's demo pane says the engine doesn't ping.
  - **S9 shoots Step 5's test organization, not the demo:** the dev stack has no demo (re-seeding it would publish `demo.vox.test`,
    production's demo domain, to CT 610), and `scripts/demo-dashboard.sh` stopped at its missing phone system. `demo-dashboard.sh s5`
    takes the test organization (refusing any other but the demo, before any ssh and in the container), and `web/scripts/dashboard-shots.mjs`
    now shoots 820×1180 as well (it shot two sizes). The demo's pane can be shot only from production (Connor's call).
  - **S8 writes six call records** (`engine/staging/step5/calls.sql`: rows, never calls) before the usage comparison, which otherwise
    compared zeros on a domain with no records. They move the seven-day count (6), the month's concurrent peak (3) and the
    `sipp-upstream` trunk's minutes (7.9 outbound) and channel peak (3). Inbound minutes per trunk stay 0 on both sides: the seed holds its
    numbers with the carrier `htc`, not the instance's `sipp-upstream`, so S8 does not prove them. `test_step5_staging.py` runs
    `calls.sql` and `records.sql` on a scratch PostgreSQL and checks the figures; the way back and S10 name each row.
  - **S5 counts the start email at 330 s**, not 300: it is due at the problem's `since` + 5 minutes and recorded at the monitor's next pass
    (a test checks every count after a hold waits the hold plus two passes).
  - **DEPLOY checkpoint B and OPERATIONS §11 recreate `api`** with the monitor and the worker when `MONITOR_ALERTS` changes: the API reads
    `.env` once and is what shows the mode (Platform → Instances, Settings → Alerts' banners). B reads the API's mode back, and checks the
    Postmark token before `on` (in production the API refuses to start on `on` without it). `engine/tests/test_step5_runbooks.py`.
- **Found, for the lead or Connor:**
  - Decision 5 says the demo's seed marks every demo endpoint expected; `manage demo seed` marks none, so the demo's conference room reads
    "without a phone", not offline (STEP5-STAGING S9).
  - vox-gateway registers with the User-Agent `PhotonVox-gateway/<version>`, with no `device=<id>` (§7's convention). It is classed `app`
    (the `apps` profile, and the table matches without case), but the `app` provider cannot join a registration to its device.
  - FusionPBX's default turns `all-reg-options-ping` on; if CT 600 kept its defaults it pings too, at FreeSWITCH's default interval (§9 #2
    is still the check).
  - WP1's departure (2) is still open; ARCHITECTURE §14 states it as it stands.
  - `scripts/rehearse-deploy.sh` is still not run (it builds images on LXC 800).
- **Done-when:** no page changed in WP11 (the web's source is untouched; only the screenshot script `web/scripts/dashboard-shots.mjs`
  gained a size), so there was nothing to look at in three sizes.
- **Full run after the review's fixes** (2026-12-12, on the tree of commit 84d859b): the same command, all green: inventory parsers, the
  LXC 800 guards (60), the API's pure tests, the agent 129, the simulator 17, the engine scripts 174 (the eight new: `calls.sql` and
  `records.sql` on PostgreSQL, the waits, S9's script, the runbooks), vox-gateway with its coverage gate, `@photonvox/calling` 1083, the
  web's types and 616 tests at 99.05 / 93.88 / 98.56 / 99.5, and the API on LXC 800 with coverage: 2523 passed, 7 skipped, all 36
  CRITICAL modules at 100%. The new tests failed on the docs before the fixes (the runbook ones against the previous commit's tree).
  `dashboard-shots.mjs` was run on the web's fictional fixture answers: three shots, 820×1180 looked at, no horizontal scroll.
- **Full run** (2026-12-12, on the tree of commit 254eb5d): `VOX_TEST_DIR=/root/vox-test/wp11 VOX_TEST_PROJECT=photonvox-test-wp11
  scripts/test-all.sh` all green: inventory parsers, the LXC 800 guards (60), the API's pure tests (1795 passed, 3 skipped), the agent 129,
  the simulator 17, the engine scripts 166 (`test_step5_staging.py` among them), vox-gateway with its coverage gate, `@photonvox/calling`
  1083, the web's types and 616 tests at 99.05 / 93.88 / 98.56 / 99.5 (nothing lowered), and the API on LXC 800 with `COVERAGE=1`: 2523
  passed, 7 skipped, all 36 CRITICAL modules at 100% line and branch. Before it, on LXC 800 in the same project: the summary, pane and
  customers API tests (46 passed), the new across-organizations test alone against the person-only key (failed) and the seed's API tests
  (8 passed).

**Deploy checkpoint B** (alerts) follows WP7, with `MONITOR_ALERTS=staff` for a shadow week.

---

## 5. Already verified vs to be verified

| Claim | State |
|---|---|
| `live` is allowed on CT 600; the agent version string is stale; the simulator does not answer OPTIONS; gateway legs are named by profile in the agent's fixtures; `network_addr` is withheld; the role limits and timeouts; `remote-test.sh` and `screenshots.mjs` are fixed to one project and port | read in the repositories, 2026-12-11 |
| Whether staging's and CT 600's `internal` profiles ping, at what interval, and what `ping-status` reads when they don't | staging: §6 S1. CT 600: Connor (§9) |
| The channel name of an HTC leg on CT 600 (`sofia/htc/…`?) | Connor (§9) |
| A live channel's `uuid` equals the call record's `xml_cdr_uuid` for the a-leg (used to deduplicate the 911 alert; until then it falls back to extension plus a 60 s start window) | staging S1, from an ordinary demo call |
| "Within a minute" | staging S5 and S6, measured |
| The feed's figures equal a direct query | staging S8; then the comparison week in Console (GATE 5) |
| How long GDMS takes to notice a phone go or come (WP8's `GDMS_SETTLE_S`, 600 s, is an estimate: two of Step 4's reads of a settled phone) | once Photon's GDMS account is connected: pull a test phone's cable and time GDMS's `device/list` status |

---

## 6. Staging verification (for the lead, after WP11; staging CT 610 and LXC 800 only, never CT 600)

**The commands, step by step, with what to expect and each way back: [STEP5-STAGING.md](STEP5-STAGING.md)** (WP11; not run).

**Before starting:** production's demo pane reads staging's agent (DEPLOY 2026-12-10), so anything that disturbs staging's `internal` profile or
agent shows there. Announce it first.
- **Profile changes:** prefer a rescan to a restart. The restart on 2026-12-11 hung.
- **Ending a call:** use `uuid_kill <uuid>`, never `hupall`.
- **Each step** has its way back written first.

| # | What | Way back |
|---|---|---|
| S1 | **Read only:** staging's `internal` profile ping settings; the `ping-status` values with pinging on and off; the demo phones' User-Agents; whether a channel `uuid` equals `xml_cdr_uuid` for the a-leg (from an ordinary demo call) | none needed |
| S2 | The simulator from WP3 (answers OPTIONS): `scripts/demo-sim.sh` with the new image; 22 demo phones still registered | the previous image |
| S3 | **Agree with A1 first** that vox-gateway answers OPTIONS. Then turn on OPTIONS pinging for registrations on staging's `internal` profile at about 15 s, by rescan. `manage set-monitor demo-sim pinging=internal` on the dev PhotonVox. All demo phones still read working | the backed-up profile settings and a rescan |
| S4 | vox-agent 0.3.0 or later on CT 610 (`agent/install.sh`, environment file kept); it runs 0.5.0 since GATE A1, so S4 is a read | `vox_agent.py.bak-<date>` and a restart |
| S5 | **A test organization** on the dev PhotonVox (LXC 800, `scripts/dev-stack.sh`, now with `monitor` and `MAIL_SINK=file:/root/vox-test/s5-mail`), not demo, on a second, **non-simulated** instance record pointing at staging, so its mail runs. Site A has 3 phones and a door; site B has 2 phones. Each phone is its own SIPp container on LXC 800 (registers, answers OPTIONS) in the compose project `vox-step5-phones`. **Cable pull:** `docker pause` one site-A phone. The pane shows it offline **within 60 s, measured from the pause**, with no site problem. With site A's per-phone alert at 5 min, exactly one email at 5 min; with it off, none. Unpause: it is back within 60 s, and one recovery email follows after 5 min stable | `docker unpause`; remove the project |
| S6 | **Site uplink:** pause both site-B phones. **One** `site_offline` within 60 s (measured), no phone problems, site A unaffected, exactly one email after the confirm time (set to 1 min for the test). Unpause: one recovery email. A 45 s pause: shown, no email | unpause |
| S7 | **Blindness:** stop the agent on CT 610 for 3 min, announced (production's demo loses `live` meanwhile). The pane reads "can't see" and phones read unknown. No partner email; one staff email in the sink | `systemctl start vox-agent` |
| S8 | **The feed:** a `vox:read` token for the test organization. Fetch the feed and validate it. `points.py` gives the legacy keys. The usage figures equal a direct read-only query of the same domain (a script in `engine/staging/`). **A written call record** with destination 911 in the test domain (a row, **never a call**) opens `emergency_call` and puts one email in the sink | delete the row |
| S9 | Screenshots of the dev PhotonVox's demo pane at three sizes (demo data only; never Hickory's) | — |
| S10 | Clean up: remove the test organization, the domain, the containers and the sink. Keep pinging and the agent (0.5.0) on staging and record them in ENGINE.md, or revert the pinging | as listed |

**Done when:**
- S5 and S6 meet the minute with measured times. If they do not, P is reported and the interval or debounce is tuned.
- The email counts are exact, and S8's figures are equal.
- Everything is recorded in the BUILD-LOG, stating what is proven on staging and what remains unproven on CT 600.

---

## 7. Coordination with A1 (agree before either side merges)

- **Migrations:** A1 has 0011–0014, and Step 5 has 0015–0016. Whoever merges second rebases `down_revision` onto the head they find, even
  when that head's number is higher, and a migration already merged is never chained again. `test_migrations.py` guards both (WP4's
  as-built).
- **App registrations:**
  - vox-gateway registers each device with the User-Agent `PhotonVox-Gateway/<version> device=<device uuid>`, and/or on the separate `apps`
    profile (SPIKES §2b).
  - This is recorded in `contract/calling/` and in ARCHITECTURE §14.
  - **Agree before A1 registers devices on any engine.** Without it, an app registration hides an unplugged desk phone, and the site rule never
    fires.
- **vox-gateway answers SIP OPTIONS** before pinging is turned on where it registers (staging now; the live engine with GATE A1a).
- **vox-agent:**
  - A1 may add operations (presence). Agent versions are raised in merge order, and `agent/CHANGES` records each.
  - Step 5's agent changes are read-only fields only.
- **The app provider:** Step 5 ships the `PhoneProvider` protocol, and A1 implements `app`. Step 5 imports nothing from A1.
- **Shared files:** both sides change only a few lines each in `App.tsx`, `Layout.tsx`, `Soon.tsx` (A1 replaces `MyPhonePage`; Step 5 replaces
  Phones, Alerts, Console, Instances and Upstreams), `test/helpers.tsx`, `screenshots.mjs`, `app/main.py` and `docker-compose.yml`. Step 5
  changes nothing in `worker.py` beyond the watchdog.
- **LXC 800:** separate test projects and folders, and separate dev web ports.

---

## 8. Proposal: the PhotonConsole change (NOT to be made without Connor's go-ahead; GATE 5)

This would be made in `~/projects/photon` on branch `photonconsole`, whose next migration is 0034. It follows the recipe in the
`api/app/sources.py` docstring and the PhotonBoard precedent. **Nothing in that repository is changed by Step 5.** At WP11, this section is
copied into `contract/console-feed/README.md`.

- **C1, enums:** `PHOTONVOX="photonvox"` in `IntegrationType` and `DeviceType`, and migration 0034 to add the Postgres enum values (pattern:
  0026). A new enum value cannot be used in the transaction that added it, so the conversion (C6) is a later, separate step.
- **C2, configuration:** `settings.photonvox_url`, with an https check in `config.py`. The value is `https://api.vox.photonind.com` through the
  shared Caddy, **never** a bare compose service name.
- **C3, the catalog and creation:**
  - a `photonvox` entry in `sources.CATALOG` with `needs_photonvox`;
  - `"photonvox"` in the `IntegrationCreate` Literal;
  - a `create_integration` branch copied from photonboard's, plus `_validated_photonvox`: fetch, then check that `organization.consoleTenantId`
    is this tenant. 401 or 403 gives 400 "rejected"; any other failure gives 502;
  - the token stored Fernet-encrypted in `secret_enc` and never returned;
  - `allow_redirects=False` and a 10 s timeout;
  - added to `_user_key_guard` and to the sync right after creation.
- **C4, the poller** (`app/pollers/photonvox.py`):
  - `fetch_document` (passing `?timezone=` as the Console site's timezone) and `check_linked` on **every poll**;
  - a pure `readings_for(body, device.config)` equal to `contract/console-feed/points.py`, in legacy mode by default;
  - trunk keys from `device.config.trunk_keys`, with a new trunk getting the next free `sipN`;
  - null values written as no reading;
  - errors meant for people as a RuntimeError subclass, shown word for word;
  - registered in `POLLER_REGISTRY`;
  - unit tests on the copied samples and golden files.
- **C5, web:** `AddSourceModal` (the kind and `TAKES_KEY`) and `labels.ts`.
- **C6, the side-by-side week, then the switch in place:**
  - A trial `photonvox` source runs on HUEPC's tenant. It is a different device, so the same keys do not collide.
  - A compare script reads both devices' latest readings key by key, hourly, and sorts every difference into one of three classes:
    - **timing**, within the feed's `collectedAt` lag;
    - **intended**, such as `ext_*` false versus stale in new mode, all profiles versus `internal`, inbound minutes by carrier, and
      `active_call_count` and `channels_in_use` with no production baseline;
    - **unexplained**, which must be zero for the week.
  - Then a staff command **converts the existing `photon_pbx` integration and its FUSIONPBX device in place**:
    - type and `device_type` become `photonvox`;
    - `managed` stays true unless Connor says otherwise;
    - `secret_enc` becomes the token;
    - `trunk_keys` are seeded from the old `trunks[].gateway_uuid` ↔ the feed's `engineGatewayId`.
  - The trial source is then deleted. Rules, conditions, automation checks, derived inputs and readings all reference `point.id`, so a new
    device would orphan Hickory's history and rules.
- **C7, done when for GATE 5:** seven days with no unexplained difference, and the converted device's points keep their ids and history.
- **C8, retire afterwards** (each command on CT 600 approved on its own):
  - on CT 600: the `photon_ro` role and its `pg_hba` line; the `photon-fpbx-shim` service, its 8780 iptables rule and its mgmtnet grant. The
    5432 rule and grant stay, because `photonvox_ro`/`rw` use them;
  - in Console: the `FUSIONPBX_*` environment and the FusionPBX poller code. The enum values stay.

---

## 9. What needs Connor

| # | Ask | Blocks |
|---|---|---|
| 1 | **Deploy checkpoints A, B and C** (DEPLOY.md, written at WP11): migrations 0015 and 0016, the new `monitor` service (about 128 MB on the shared host), `OPS_ALERT_EMAIL` (which address? set in production's `.env` **before checkpoint A ships the monitor**: without it nobody is told when monitoring stops, and `deploy.sh` warns), `MONITOR_ALERTS=staff` for a shadow week and then `on` | the pane and alerts in production |
| 2 | **Two read-only looks at CT 600:** (a) whether `internal` sends OPTIONS pings to registrations, and at what interval, and whether HTC's gateway pings; (b) an HTC leg's channel name during a call | "within a minute" for Hickory; correct trunk legs (today's dashboard too) |
| 3 | If CT 600 does not ping: turn it on for `internal` in a quiet hour with test calls, or accept "offline when the registration expires" for HUEPC | GATE 5's minute on the live engine |
| 4 | **vox-agent 0.3.0 or later on CT 600** (DEPLOY.md P6 installs the repository's: 0.5.0 on `lead`; environment file kept), then `manage set-monitor live-a trunk=htc:htc pinging=…` in production | trunk legs, per-trunk channels, the three-way ping |
| 5 | Optional: seal `photonvox_ro` as live-a's monitoring login (`manage set-monitor-db`) | the monitor's own connection budget |
| 6 | **Who receives HUEPC's alerts**, confirming "the partner's contacts" = partner owners and admins, otherwise the organization's owners, plus extra addresses. Alert mail from production's Postmark (a shared allowance; sender `vox@photonind.com`). One real alert email to Connor from the dev stack, to see the wording | alerts in production |
| 7 | **Decisions:** (a) the site email after a 5 min confirm time (the pane within a minute) versus GATE 5's "and sends the alert" read as within the minute; (b) no quiet hours for urgent alerts, and an "open hours only" switch for the per-phone alert; (c) `ext_<n>_registered`: legacy mode or new mode at the switch, and whether it counts app devices once A1 exists; (d) whether the Console source stays staff-managed after the switch; (e) the capability for alert settings, acknowledge and snooze (proposed `vox.phone_system.build`, or a new `vox.alerts.manage`); (f) whether the site home becomes the site's dashboard; (g) a `vox:platform:read` feed for Photon's own Console organization, now or later | WP6–WP10, §8 |
| 8 | **Hickory's visible change:** "7 of 10 phones" becomes "7 of 7 online · 3 extensions without a phone", unless those 3 users have phones (then they are marked "expected") | the dashboard after checkpoint A |
| 9 | **GATE 5:** the Console change (§8), its deploy, the trial week, the conversion, then retiring `photon_ro` and the shim (each a CT 600 command) | GATE 5 |
| 10 | The GDMS key and test phones | GDMS as the second source (Step 4) |

---

## 10. Risks

- **Pinging is unverified on CT 600.** Without OPTIONS pings, a pulled cable shows only when the registration expires, often tens of minutes
  later. The `pinging_profiles` gate keeps the pane honest, but GATE 5's minute holds only where the engine pings.
- **The demo during staging work.** If staging pings before the simulator answers OPTIONS, every demo phone reads offline, on production's demo
  pane too. S2 comes before S3.
- **A1's registrations.** Without the agreed User-Agent or profile, app devices hide desk phones and the site rule never fires. A1 must not
  register devices on any engine before the agreement.
- **Inbound HTC legs** on CT 600 are probably counted as internal until agent 0.3.0 (or later) and `trunk_profiles` are in place. This affects today's
  Hickory dashboard and the feed's `channels_in_use`.
- **Engine connections.** `photonvox_rw` allows 4, shared by everything. The monitor holds at most 1 per instance, every 60–300 s, or none of
  them once `photonvox_ro` is sealed (§9 #5). The dashboard's 35-day read stays per request (cached 10 s), as today.
- **Scale.** One `live` call per domain every 15 s is fine at R1's size. Many domains per engine will need a cross-domain agent operation, which
  is a later CT 600 change.
- **The comparison week has intended differences:** `ext_*` in new mode, all profiles versus `internal`, inbound minutes by carrier versus
  `network_addr`, and calls and channels with no production baseline. The compare script classifies them, so they are not read as failures.
- **Inbound minutes** are attributed by the carrier of the dialed number. That is equal only while one carrier delivers each number; a second
  carrier on the same numbers needs revisiting.
- **Extensions without a phone** under "auto" stay invisible until an admin marks them "expected". That is the cost of no false alarms; the pane
  lists them so they can be checked.
- **Desk-phone recognition** relies on User-Agent patterns. An unknown model still counts (it is `unknown`, not excluded). An unknown softphone
  would count as a fixed phone and could hide a desk phone's absence; unknown User-Agents are reported daily, so the lists grow from evidence.
- **The coverage ratchet is tight** (web statements were last measured at exactly 98.0). Every new branch needs its test; extracting
  `usePolling` with fake-timer tests helps.
- **Two branches on one tree.** The worktree, the provisional migration numbers, new files for the monitor's types and pages, and small edits to
  shared files keep the merge with A1 small.
