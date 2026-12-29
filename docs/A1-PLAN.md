# PhotonVox phase A1 plan: gateway, engine and browser softphone

**What this is today:** the build plan of the gateway, the calling engine and the browser softphone, all built and live; kept because code and contracts cite its sections as their specification. Its schedule, gates and open decisions are history. The build guide, the build log and the gate report it names are no longer in the repository.

**Status:** built 2026-12-11/12, P0-P12 with P6b and P6c; each section's "Built" notes say where the build differs. On staging M1 passes 9 of 9 and M2's proofs 1-13 and 16 pass
49 of 49 (2026-12-12). Not proven, and accepted as it is: OPERATIONS.md §16.

**Read first:**
- [ARCHITECTURE §18a](ARCHITECTURE.md#18a-the-photonvox-app-phase-a) and decisions 20–28
- [DEV.md](DEV.md), "Testing rules" and "Security must-haves"
- [SPIKES §2](SPIKES.md#2-phase-a-spikes-a0-the-photonvox-apps-calling-started-2026-12-11) (2a–2d, the A0 spikes on staging)

**Decisions of 2026-12-11:**
- The PhotonVox app is its own app, not a module of the suite's Photon app.
- A1 starts now and does not wait for GATE 6.

**Where this plan comes from:** three drafts (security first, thin slice first, operations first), merged here and checked against the repo. §2 lists the choices made between the drafts. §3 lists the repo facts the plan relies on. BUILD-GUIDE phase A still defines GATE A1. This file says how to get there, package by package.

---

## 1. What A1 delivers

| Milestone | What it proves | Reached in |
|---|---|---|
| **M1: first call** | A headless browser device, paired by code, connects to the real `vox-gateway` with its device key. It calls the echo and a SIPp desk phone through the `apps` profile on staging, in both directions. | L1 |
| **M2: GATE A1's done-when** | Browser to and from a desk phone, an outside number (SIPp upstream) and another browser. Blind and attended transfer, park and pickup. Desk phone and browser ring together. A signed-out device is refused within seconds. Calls still work with vox-api stopped. The web softphone has been reviewed at three sizes. The security review is done. | L2, P12 |
| **M3: presence** | Colleagues' states on the Calls page | P11, L3 |

**Everything lands on `main` dormant:**
- Migration 0011 only adds tables and columns.
- No instance in production has a gateway, so no line is callable there.
- The softphone shows only when a line has a gateway.
- `ring` defaults to today's behavior, and the compiler emits it only when it is not the default. Any other value is refused (and the Users page does not offer it) unless the phone system's instance has a gateway, so on main every user's calls ring everywhere (§9.6).
- The gateway is installed nowhere until L1, and only on staging.

## 2. Decisions this plan takes

The lead may overturn any of these. Items marked **Connor** are listed again in §17.

| # | Decision | Why | Drafts |
|---|---|---|---|
| D1 | **The gateway speaks SIP over plain WS on 127.0.0.1 to a separate `apps` sofia profile**, not SIP/TLS. P0 corrects ARCHITECTURE §18a ("over SIP/TLS") and BUILD-GUIDE A1 ("SIP over TLS to FreeSWITCH"). **Connor: confirm.** | SPIKES §2b: FreeSWITCH builds the WebRTC SDP only for WebSocket registrations, and the gateway never parses SDP. The desk phones' `internal` profile never changes. | all three |
| D2 | **The `apps` profile is infrastructure, installed by a reviewed script** that clones `internal` and applies fixed overrides. It is not written by the cloud adapter. | A table-level grant on `v_sip_profile_settings` would let a compromised vox-api reconfigure the desk phones' profile. CT 600's `photonvox_rw` cannot write these tables, and `apply_instance` refuses CT 600 anyway. The profile changes rarely, in a window. | 1, 2 (not 3's `profiles.py`) |
| D3 | **Registry push, per phone system.** vox-api pushes a full snapshot of one phone system (its domain) to the instance's gateway, signed. The revision is `max(previous + 1, unix ms)`. The gateway is bound to one instance id, keeps each snapshot on disk as received, and serves from it while vox-api is down. There is no pull. | One change pushes one organization, not the whole instance. Revocation needs no separate delta path. Moving a phone system later (R2) is a delete on one gateway and a put on another. The revision formula survives a database restore. Only the cloud opens connections to the engines, as today. | 2's per-domain snapshot, 1's revision formula; 3's revoke deltas dropped |
| D4 | **The whole snapshot body is AES-256-GCM sealed** with a key derived from the per-instance gateway secret by HKDF. The AAD binds instance, domain and revision. The request is HMAC-signed in vox-agent's exact form. | WireGuard ends at the mgmtnet hub, so plain HTTP there is readable. Sealing the whole body also hides names and extensions, not only passwords. Using vox-agent's signature form unchanged lets `app/engine/agent.sign()` be reused. | 1, 3 (not 2's per-field seal) |
| D5 | **The gateway holds credentials only for lines with at least one active device.** vox-api never holds the TURN secret; the gateway mints TURN credentials. | Smaller blast radius for a compromised gateway (decision 21: "per call"). | all three |
| D6 | **Devices bind to (phone system, user key), never to the extension number.** | A renumbered extension gets a new v_extensions row and a new password (`uuid5(ps, "extension:<ext>")`). The registry follows the user. | all three |
| D7 | **A PhotonID person is linked to a phone user by an explicit `phone_user_link` row**, set by an admin. Email is only a suggestion. Only a person with a **direct** (not partner) access row in the organization can be linked. **Connor: confirm the partner rule.** | Email matching (`routes/integrations._answered_by`) would hand an extension to anyone with a matching directory email. The link sits outside the document, so undo never re-links anyone. | 1, 3 (not 2's email rule) |
| D8 | **No new capability.** Your own lines and devices use `vox.self.manage`; admins' devices, links and pairing codes use `vox.phone.enroll`. | `roles.py` and `catalog_hash()` stay unchanged, so nothing is republished to the production directory. | all three |
| D9 | **Device keys are ECDSA P-256.** Public keys are SPKI DER in base64url; signatures are IEEE P1363 (raw r‖s, 64 bytes) in base64url. The connect signature binds the device, a per-socket nonce and the **host the device dialed**, taken from its own stored URL, not from the gateway's hello. | The Secure Enclave, StrongBox/Keystore and WebCrypto all hold non-exportable P-256 keys, and WebCrypto signs P1363 natively (A3 converts from DER). Taking the host from the device's own URL means a relay cannot reuse a signature. | 2's host rule; encoding from all |
| D10 | **Where calls ring:** *everywhere* is today's behavior. *App only* writes the extension's `dial_string` so it reaches `apps` contacts only. *Desk only* means the gateway does not register that line's devices (outgoing calls still work). Validation refuses *app only* for a user whom a 911 call-back number rings directly, because the desk phone still places 911 calls (§9.6). **Connor: confirm**, both. | Desk-only needs no assumption about which profiles desk phones use (CT 600 also has IPv6 twin profiles). App-only can only be done in FreeSWITCH. | 2, 3 (not 1's desk dial string) |
| D11 | **Adopted phone systems (HUEPC) get no app lines in A1.** Validation refuses a non-default `ring` on them, and the builder never emits `dial_string` on adopted targets. | They have no `engine_secret` (decision 32), and `adopt()` would write `NULL` over a hand-set dial string (checked in `fusionpbx.py`: a column missing from `fresh` is always written). | 1 |
| D12 | **Browser devices are registered at FreeSWITCH only while connected, plus 60 s of grace.** Devices that can be woken by push (A3) stay registered. | A closed tab must not hold calls. "Not registered" then routes to voicemail as designed. | all three |
| D13 | **QR pairing is built in A1** (API, admin UI showing the code and its payload, test harness). The QR image is drawn in A3, when the first scanner exists. The browser softphone enrolls with PhotonID only. | Decision 25. No QR dependency before something can scan one. The harness pairs headless devices without OIDC. | 1, 2 |
| D14 | **Device-signed requests to vox-api (`current_device`, the nonce table, the `X-PhotonVox-Device` header) wait for A3.** | In A1 the browser uses its PhotonID token. A paired device is told it was signed out by the gateway at connect. This also avoids a CORS header change. | 2 |
| D15 | **Revocation never cuts an emergency call in progress.** The session closes when that call ends. **Connor: confirm.** | BUILD-GUIDE §8: nothing PhotonVox does may block 911. | 1 |
| D16 | **Auto-answer INVITEs (pages, intercom) are answered 480 by the gateway**, so apps never take pages in A1. **Connor: confirm.** | An auto-answered browser microphone is a privacy problem. | all three |
| D17 | **`@photonvox/calling` has no runtime dependencies.** web/ imports it through a source alias (option B), and the web image builds from the repo root. | Keeps `web/package-lock.json` as it is. Electron (A2) wraps web/. Workspaces can be reconsidered in A3. | all three |
| D18 | **Go 1.27.5 at `~/.local/go1.27.5`** (checksum-verified; *raised from the suite's 1.27.4 by the lead on 2026-12-12: govulncheck found GO-2026-7052 (net/http http2) and GO-2026-7038 (encoding/json) reachable in 1.27.4, both fixed in 1.27.5; the shared `~/.local/go` that PhotonGuard and PhotonEdge use is untouched, and their pin is Connor's call*). The module is `github.com/ConnorEhrgood/photonvox/gateway` with `go 1.27`. | The spike's `go 1.27.5` (`~/opt/go`) does not build on the pinned toolchain. | all three |
| D19 | **Presence comes from vox-agent's existing `live` operation.** The gateway calls it on the engine itself, with its own agent secret limited to `live`. `live` gains a `parked` list. | ARCHITECTURE: "through vox-agent". No ESL in the gateway, and no new presence operation to maintain. | 1 |
| D20 | **Call history in A1 is this browser session's calls only.** Server history waits for the CDR copy (BUILD-GUIDE §5 `call`, not built). P0 notes this in BUILD-GUIDE A1. | BUILD-GUIDE A1 says "history from the CDR copy", which does not exist. | 2 |
| D21 | **Device ↔ gateway is always TLS**, with a self-signed certificate on staging. | One code path; no plaintext mode to misconfigure. | 1, 3 |

## 3. Repo facts this plan relies on (checked 2026-12-11)

| Fact | Where |
|---|---|
| `_verified` accepts only `OIDC_WEB_CLIENT_ID` tokens except on `current_person_any_app` (GET /v1/summary), plus `OIDC_APP_CLIENT_IDS` (the Android app) on `deps.APP_ROUTES` only ([A3-SIGNIN.md](A3-SIGNIN.md)). A1's browser uses the web client, so nothing changes there. | `api/app/deps.py` |
| `tenant_ctx` refuses every non-read on a suspended organization for non-staff (403 `organization_suspended`). Sign-out must not go through it unmodified. | `api/app/deps.py` |
| `vox.self.manage` is in every role; `vox.phone.enroll` is admin and owner. `ORG_ONLY` holds only `vox.entry.manage`. | `api/app/roles.py`, `access.py` |
| `engine_secret(phone_system_id, label "extension:<ext>", tenant_id, sealed)` has no app policy and is in `test_rls.SYSTEM_ONLY`. | `models.py`, `tests/api/test_rls.py` |
| `_Builder.extension` writes `limit_max="5"` and `call_timeout=30`, and no `dial_string`. `adopt()` writes any built column that is missing from `fresh`. The importer treats `dial_string` None/"" as the default. gate-1c denies only `password` on v_extensions. | `engine/fusionpbx.py`, `importer.py`, `engine/live/gate-1c.sql` |
| `compile_plan` emits `"voicemail": False` only when off: the pattern for `ring`. | `compiler/compile.py` |
| vox-agent `live` already returns `profile` per registration, plus channels with `callstate` and `presence`. It is domain-scoped by `VOX_AGENT_DOMAINS`. It has one secret, 16 slots and a `MAX_SMALL` of 256 KiB. | `agent/vox_agent.py` |
| `dashboard._phones` counts any registration as online. | `api/app/dashboard.py` |
| The newest migration is `0010_demo.py`; production is at 0010. | `api/alembic/versions`, DEPLOY.md |
| CT 610 has also been **production's `demo-sim` instance since 2026-12-10**: production publishes and reads the demo there over mgmtnet (grant console → tcp/5432, 8780). A FreeSWITCH restart there takes the production demo down. ENGINE.md does not say this yet. | DEPLOY.md, DEMO.md P4–P5 |
| A `simulated` instance takes demo organizations only. A1's test organization needs the dev stack's non-simulated staging instance. | `models.py` |
| The dev stack (LXC 800) has no worker and no web. `manage publish` publishes synchronously. | `docker-compose.dev-lxc.yml`, `manage.py` |
| `scripts/smoke-stack.sh` ships only `api/`, `docker-compose.yml` and `.env.example`, so it cannot prove a web image built from a new context. `scripts/deploy.sh` archives `api web docker-compose.yml docker-compose.prod.yml deploy`. | scripts |
| `web/nginx.conf` sends `Permissions-Policy: camera=(), microphone=(), …`, and `connect-src` lists only the API, OIDC and directory origins. | `web/nginx.conf` |
| The Platform → Instances page is a `NotYet` stub, so A1's gateway health goes through a manage command, not a page. The `my-phone` route is a `NotYet` stub. | `web/src/pages/Soon.tsx` |
| `tests/unit/test_dashboard.py` and `test_contract.py` are unit tests. `api/requirements.txt` already has `cryptography` 50.0.2 and `jsonschema` 4.25.1. | api |

---

## 4. Rules for every package

- **Agents never ssh to any host.** Only the lead does, and only for L0–L3, on staging CT 610 (`ssh -i ~/.ssh/vox_staging root@10.10.0.60`) and LXC 800.
  - CT 600, `py` and the mgmtnet hub are GATE A1a: Connor's go is needed per command.
  - Agents use LXC 800 only through `scripts/remote-test.sh` and `scripts/smoke-stack.sh`.
- **Never print a secret.** That covers SIP passwords, gateway, TURN and agent secrets, pairing codes, SDP and digests. Gateway logs are tested for this. Never print `~/.config/photonvox/spike-webrtc.env` (BUILD-LOG 2026-11-27 records one slip).
- **Never dial 911, 933, 988 or N11 on any engine.** The emergency rules are proven against the in-process fake FreeSWITCH only.
- **On CT 610** (also the production demo's engine):
  - use `uuid_kill <uuid>`, never `hupall`;
  - never `sofia profile … restart`;
  - never touch `table inet vox_guard`;
  - `scripts/staging-check.sh` must pass before and after every change;
  - a FreeSWITCH restart needs Connor's OK on the time.
- Engine packages are installed with `--no-install-recommends`.
- **Commits** use Connor's noreply identity with **no AI or tool attribution**; the suite rule overrides any harness default. Agents may push photonvox to origin. Agents never deploy.
- Use US spelling, plain sentences, and a dated BUILD-LOG entry for each session.

---

## 5. Packages, in dependency order

| ID | Package | Owner | Depends on | Size (agent-days) | Runs on |
|---|---|---|---|---|---|
| P0 | Foundations, build wiring, doc corrections | agent | — | 1.5 | runner, LXC 800 (smoke) |
| L0 | Read-only facts on staging | lead | — | 0.5 | CT 610, read only |
| P1 | Contracts: `contract/calling/v1`, `contract/gateway/v1`, vectors | agent | P0 | 2 | runner |
| P2 | vox-api: links, devices, pairing (migration 0011) | agent | P1 | 5 | runner, LXC 800 |
| P3 | vox-api: registry build, push, revocation hooks, operator commands | agent | P2 | 4 | runner, LXC 800 |
| P4 | Where calls ring: document, validation, compiler, builder, Users control | agent | P0 (L0 for the dial-string template) | 3 | runner, LXC 800 |
| P5 | vox-gateway core | agent | P1 | 4 | runner |
| P6 | vox-gateway SIP and calls, fake FreeSWITCH, testbed | agent | P5 | 6 | runner |
| P7 | `@photonvox/calling` (core, browser adapters, `route()`) | agent | P1 | 5 | runner |
| P8 | vox-agent: a second, gateway-only client secret; `parked` in `live` | agent | P0 | 1.5 | runner |
| P9 | Engine scripts, installers, staging seed, headless harness | agent | P5, P7, L0 | 3 | runner |
| L1 | **M1** on staging | lead | P3, P6, P8, P9 | 2 | CT 610, LXC 800 |
| P10 | Browser softphone in web/ | agent | P7 (API shapes from P2/P3) | 7 | runner, LXC 800 |
| L2 | **M2**: GATE A1 proofs plus the operational proofs | lead | L1, P4, P10 | 4 | CT 610, LXC 800 |
| P11 | Presence (gateway fan-out, client, People list) | agent | L1 | 3 | runner |
| L3 | Presence on staging | lead | P11 | 0.5 | CT 610 |
| P12 | Security review, docs, GATE A1 report, GATE A1a proposal files | lead + agent | L2 | 2.5 | runner |
| P13 | Optional, non-gating: self-service ring; own call history | agent | P3, P10 | 3 | runner, LXC 800 |

In all, about 50 agent-days. With three or four lanes in parallel this fits ARCHITECTURE's 5–6 weeks.

```
P0 ─┬─ P1 ─┬─ P2 ─ P3 ──────────────────────────┐
    │      ├─ P5 ─ P6 ─────────────────┐          │
    │      └─ P7 ─────────┬────────────┼─ P9 ─ L1 ─┬─ L2 ─ P12 (GATE A1)
    ├─ P4 (+ L0) ─────────┼────────────┼───────────┤
    ├─ P8 ────────────────┼────────────┘           ├─ P11 ─ L3
L0 ─┘                     └─ P10 ──────────────────┘
```

The critical path is **P0 → P1 → P5 → P6 → P9 → L1 → L2**. P2/P3, P4, P7, P8 and P10 run beside it.

### P0: foundations, build wiring, doc corrections

**Docs:**
- In ARCHITECTURE §18a "The pieces", change "(over SIP/TLS, …)" to "over SIP on a WebSocket on 127.0.0.1, to the instance's `apps` sofia profile (SPIKES §2b)".
- In BUILD-GUIDE A1, change "SIP over TLS to FreeSWITCH" the same way. Each change gets a dated note citing SPIKES §2b.
- In BUILD-GUIDE A1, add: "history: this session's calls in A1; server history with the CDR copy (§5 `call`)".
- In BUILD-GUIDE "Start here", mark phase A as "A1 in progress (docs/A1-PLAN.md)".

**Skeletons:**
- `gateway/go.mod`: module `github.com/ConnorEhrgood/photonvox/gateway`, `go 1.27`, requiring `github.com/emiago/sipgo v1.7.5` and `github.com/coder/websocket v1.8.16` (the versions the spike proved).
- `gateway/cmd/vox-gateway/main.go`, which prints its version (`-ldflags -X …/internal/config.Version=<sha>`).
- `packages/calling/package.json`: `@photonvox/calling`, private, `"type": "module"`, no `dependencies`. devDependencies: `typescript ~6.0.2`, `vitest ^5`, `@vitest/coverage-v8 ^5`, `ajv ^8`, `fake-indexeddb` (pinned). It has its own `package-lock.json`.
- `packages/calling/tsconfig.core.json`: strict, `verbatimModuleSyntax`, `erasableSyntaxOnly`, `noUnusedLocals/Parameters`, `lib: ["ES2022"]` with no DOM, covering `src/core/**` and everything under `test/` except `test/web/`.
- `packages/calling/tsconfig.web.json`: the same plus DOM, covering `src/web/**` and `test/web/**` (tests that need the DOM). `scripts/check-typed.sh` fails if a `.ts` file under `src/` or `test/` is in neither.
- `packages/calling/vitest.config.ts` (environment `node`) and `packages/calling/src/core/index.ts` exporting `VERSION`.
- `contract/calling/v1/README.md` and `contract/gateway/v1/README.md` (stubs filled in by P1).

**Test entry points:**
- `Makefile`: `GO ?= $(HOME)/.local/go/bin/go`.
- `make test-gateway`: `cd gateway && $(GO) vet ./... && $(GO) test -race -count=1 -cover ./... && scripts/cover-gate.sh`.
- `make test-calling`: `cd packages/calling && npx tsc --noEmit -p tsconfig.core.json && npx tsc --noEmit -p tsconfig.web.json && npx vitest run --coverage`.
- Two new steps in `scripts/test-all.sh`. The gateway step first checks that `$(GO) version` reports go1.27.5 (D18).

**Web wiring (option B):**
- In both `web/vite.config.ts` and `web/vitest.config.ts`, `resolve.alias`:
  - `'@photonvox/calling'` → `../packages/calling/src/core/index.ts`
  - `'@photonvox/calling/web'` → `../packages/calling/src/web/index.ts`
- `web/vite.config.ts` gets `server.fs.allow: ['.', '../packages/calling/src']`. (The first draft said `['..']`; with `host: true` that let the LAN dev server serve the whole repo root, so P0 narrowed it.)
- `web/tsconfig.app.json` gets the matching `paths`.
- Web's tsc will type-check the package source under web's options, so the package follows them.

**Image build:**
- `docker-compose.yml` web: `build: {context: ., dockerfile: web/Dockerfile}`.
- `web/Dockerfile` COPY paths become `web/…` plus `packages/calling/src`, and `npm ci` runs in `web/`.
- A root `.dockerignore` excludes node_modules, api, agent, sim, spikes, gateway and docs.
- `scripts/deploy.sh`: `git archive HEAD api web packages docker-compose.yml docker-compose.prod.yml deploy`.
- `scripts/smoke-stack.sh`: ship `web packages` too. Today it ships only `api/`. Add a check that the web container answers on 8080.

**Done when:**
- `make test-gateway` and `make test-calling` pass on the runner (empty suites).
- `cd web && npx tsc --noEmit -p tsconfig.app.json && npx vitest run --coverage` passes with a test importing `VERSION` from `@photonvox/calling`.
- `node ../photon-ui/scripts/sync-vendored.mjs web/src --css --base --auth --check` passes.
- `scripts/smoke-stack.sh` builds and starts the web image from the repo-root context on LXC 800.
- `scripts/test-all.sh` lists the new steps.

### L0: read-only facts on staging (lead)

Every command is a read on CT 610. Record each answer with its command in a new **SPIKES §2e "Facts read for A1"**. Nothing on CT 610 changes.

| Fact | Used by |
|---|---|
| FusionPBX 5.5.12's default user dial string (the directory script under `/var/www/fusionpbx/app/switch/resources/scripts/`, and any `v_vars`/`v_default_settings` it reads). Whether a non-empty `v_extensions.dial_string` replaces it verbatim. Whether PhotonVox-built rows hold `NULL` or `''` in `dial_string`. | P4 template; P4's "no write on existing rows" assumption |
| `internal`'s settings (`v_sip_profile_settings` names and values, including `multiple-registrations`, `ws-binding`, `apply-*-acl`, `rtp-ip`, `ext-rtp-ip`); the columns of `v_sip_profiles`, `v_sip_profile_settings` and `v_sip_profile_domains` | P9 apps-profile SQL |
| Ports 5090, 5091, 8443, 8782, 3478 and 5349 are free (`ss -ltnup`); FreeSWITCH's RTP range | P9 profile, coturn relay range |
| The valet park dial plans seeded per domain: the park codes, the slot range, the lot name; what `valet_info` prints | P6 park and pickup, P8 `parked` |
| fail2ban jails and `ignoreip`; FusionPBX event guard: is 127.0.0.1 ever banned after 401 challenges? | P9, L1 |
| The iptables INPUT rules: the anchor line in `/etc/iptables/rules.v4`, the `-i lo` accept, the existing accepts for 10.10.0.80 and 10.2.1.5. Which address the runner's traffic arrives from (SPIKES §2a saw 10.10.0.11). | P9 `a1-firewall.sh` |
| `mod_opus` state; spike 2a's edits and backups (`*.bak-webrtc-20261211T191314Z`) | P9 `webrtc.sh` |
| Free memory and CPU (2 cores, 2 GB) with the demo running | gateway and coturn memory limits |

**Done when:** SPIKES §2e holds every fact, with the command used.

### P1: contracts (spec §6)

**Files:**
- `contract/calling/v1/`: `README.md`, `calling.schema.json` (JSON Schema 2020-12, one `$def` per message, a top-level `oneOf` on `type`, `additionalProperties: false` everywhere), `samples/<type>.<n>.json`, `invalid/*.json`, `vectors.json`.
- `contract/gateway/v1/`: `README.md`, `registry.schema.json` (the plaintext snapshot), `envelope.schema.json` (the PUT body), `status.schema.json`, `samples/`, `invalid/`, `vectors.json`.

**Tests in three languages:**
- Python: `api/tests/unit/test_calling_contract.py` and `test_gateway_contract.py` (`Draft202012Validator`, as `test_entry.py` does).
- Go: `gateway/internal/protocol/contract_test.go`, with `santhosh-tekuri/jsonschema/v6` as a test-only dependency and a strict `DisallowUnknownFields` decoder that must agree with the schema on every sample.
- TS: `packages/calling/test/contract.test.ts` (ajv; the runtime guard must agree with ajv on every sample), and `test/gateway-contract.test.ts` (ajv over the gateway contract's samples and invalid cases; P1 fix, 2026-12-11).

**Vectors** are reproduced byte-exact in each language:
- connect, enroll and pair signing strings, with a valid P1363 signature from a **TEST-ONLY** key and negative cases (one bit flipped, a DER encoding, another key, the wrong label, another host);
- HKDF → AES-GCM registry sealing with a fixed nonce;
- an `X-PhotonVox-Signature` header;
- a TURN REST credential.

**P1-specific test:** `test_no_device_message_can_carry_a_sip_password`. It walks every message `$def` and fails on any property named `password`, `secret`, `authorization`, `digest` or `sip_password`. `credential` is allowed only inside `ice.servers[]`.

**Done when:** the three suites validate every good sample, refuse every invalid one with the field named, and reproduce every vector.

**Built (2026-12-11).** [contract/calling/v1/README.md](../contract/calling/v1/README.md) and
[contract/gateway/v1/README.md](../contract/gateway/v1/README.md) now hold the contract in detail; where they are more exact than §6, they win.
What P1 settled or changed:
- The Go decoder (`gateway/internal/protocol`: `Decode`, `Encode`, the message types and constants) reads each object with a walker that
  marks every key it reads and refuses the rest, naming the field. It does not use encoding/json's `DisallowUnknownFields`, which matches keys
  case-insensitively and does not say which nested object held the unknown key. The TypeScript guard (`src/core/protocol/guard.ts`, 100%
  lines and branches from P1 on) is built the same way and checks both directions.
- A parking slot is 1–4 digits, not 1–3 (§6.2 above). Feature names are a pattern, so an older device never refuses a newer `hello`.
- An ack's result is told apart by its first field (`session`, `servers`, `sdp`, `slot`, `states`, else empty). A line's `reason` is one of
  `registry_stale`, `credential_refused`, `no_credential`, `engine_unavailable`, present exactly when the line is unavailable.
- Every time carries milliseconds, the registry's `until` too. A registry `public_key` is the uncompressed 91-byte P-256 SPKI only.
- Vectors come from `contract/make_vectors.py` (RFC 6979 signatures, so Python and Go reproduce them byte for byte; WebCrypto verifies).
  They add strict base64url (Go's decoder skips `\r\n` even in `Strict()`), the connect host from a URL, and pairing-code normalization that
  refuses non-ASCII before upper-casing (`ß` upper-cases to `SS` in Python and JavaScript, not in Go).
- `packages/calling` tests get the contract files through vitest's `provide` (no `@types/node`). `gateway/scripts/cover-gate.sh` still
  allows its targets to be missing while `internal/` holds only `internal/config` and `internal/protocol`.

**Review fixes (2026-12-11).** What changed for the packages that follow:
- `connect.resume` and `ready.calls` hold up to **16** calls (`protocol.MaxListedCalls`, `MAX_LISTED_CALLS`), not the call cap of 3:
  emergency calls bypass the cap (§10.7). P5: the gateway never holds more than 16 calls for one device and never ends an emergency call
  because a `resume` left it out (§10.4, §10.7).
- P6: a ring's `from` is `protocol.NormalizeCaller` of the From header, so no caller ID stops a ring (§10.6; calling README "Caller ID",
  vectors `callers`).
- P5, P3: the registry PUT is at most **16 MiB** (was 2 MiB), so every snapshot the schema accepts fits; vox-api writes compact JSON and
  leaves out the oldest tombstones first. The rules across fields and DELETE's kept revision are in the gateway README, with stateful cases
  in `contract/gateway/v1/semantic/` that P5's `internal/registry` must answer.
- P5, P7, P9, A3: one valid signature vector has a short `r` or `s` (left-padded); its unpadded form is a negative case.
- P6: the pickup template is `*{slot}` (§10.2).
- The Python suite proves every place in both contracts is closed (no open object, map or item-less array outside the two named maps
  and `$defs/result`), and the TypeScript suite runs ajv over the gateway contract too.

### P2: vox-api links, devices and pairing (spec §7, §8.1–8.3)

**Files:**
- `api/alembic/versions/0011_app_devices.py` and the models.
- `api/app/devices.py` (pure; CRITICAL).
- `api/app/routes/devices.py`, included in `main.py`.
- `deps.require(…, while_suspended=True)`.
- The throttles.
- The audit actions.

**Test bookkeeping:**
- `tests/check_critical.py` gains `app/devices.py`.
- `test_rls.SYSTEM_ONLY` gains `gateway_push`.
- `test_site_scope.SITE_AWARE` gains each new `sites=True` route, with a one-line reason.
- `test_tenants.test_there_are_tenant_routes_to_check` gains the new tenant GET routes.
- `tests/api/conftest.py clean()` clears every new throttle.

**Tests:**
- `tests/unit/test_devices.py`: key parsing, proofs, codes, rule tables.
- `tests/api/test_devices.py`: routes, RLS, audit, isolation, site scope, the concurrency of single-use codes.
- `tests/api/test_migrations.py`: `downgrade 0010` then `upgrade head`.

**Done when:** `make test-unit` passes, and `COVERAGE=1 scripts/remote-test.sh` passes on LXC 800 with `check_critical` at 100% (including `app/devices.py` and `app/deps.py`).

**Built (2026-12-11, branch `a1/p2`).** Migration `0011_app_devices.py`, the four models and the three `PbxInstance` fields, `app/devices.py`,
`app/routes/devices.py` (routers `tenant`, `me`, `pair`), `deps.require(…, while_suspended=True)` with `deps.WHILE_SUSPENDED`, and every
bookkeeping item above. `service.serves_apps` now reads the `gateway` column (P4 left `getattr`). Where the build differs from §7 and §8.1–8.3,
or says what they left open:
- **Keys.** `parse_public_key(b64url)` returns the key and its SPKI DER, and accepts only the 91-byte uncompressed P-256 SPKI, the form
  `contract/gateway/v1` carries (README "The snapshot"), not any SPKI up to 200 characters. The two TEST-ONLY keys of
  `contract/calling/v1/vectors.json` are refused (422): their private halves are published. A key that does not parse is a 422 from the body's
  validation, so `may_enroll`'s codes stay the plan's eleven.
- **`line_state(line)`** sits beside `may_enroll` in `devices.py` (the same rule table): `/me/lines` shows it, and making a pairing code is
  refused (409 with the state) for a line a device could not use (`not_published`, `adopted`, `no_credential`, `no_gateway`), so an admin is
  never handed a code that can only fail.
- **Answers.** Refusals are `{code, detail}`: 403 for `suspended` (as `organization_suspended`), `not_linked` and `site_not_reached`; 409 for
  the line's states, `too_many_devices` and `key_in_use`; 422 for `bad_proof` and `stale_proof`. Lists are wrapped: `{lines}`, `{people}`,
  `{devices}`, `{codes}`, and `GET …/phone-system/links` answers `{users, people}`, where `people` are the direct members who can be linked
  (the admin UI's choice list). A device is shown with `key_hint` (the first 8 hex digits of `key_sha256`), never its key.
- **Links.** A link held by a partner grant counts for nothing (`_my_links`): partner staff see no lines and no directory, and enrolling is
  `not_linked`, whatever a row says. Ending a link (DELETE, or PUT to another person) signs out **every** active device of the line, paired
  ones too (`link_removed`). PUT to the same person changes nothing and records nothing. There is no bulk "link all suggested" route: the UI
  sends one PUT per user. The person linked must be someone the admin sees (`sees_member`).
- **Your lines and directory.** `/me/lines` leaves out a line at a site your grant does not reach (the route narrows; it is not shown as a
  state), and shows a linked user no longer published as `not_published` with `extension`, `name` and `site_id` null. `/me/directory` answers
  only a person with a link in the organization, and only the users at sites their access reaches.
- **Pairing** needs no link (the admin who made the code for that user vouches): `linked` and `site_reached` are passed as true, the rest is
  the enrollment's table, and every refusal is logged at info with the code's id (never the code) before the uniform 404. A code whose phone
  system is gone, or is no longer the organization's, is one more such refusal (`no_phone_system`). A malformed body is a 422. The throttles
  are a dependency: FastAPI runs them after it parses the body as JSON and before it validates it, so they count every request whose body is
  JSON, also one that then fails validation; a body that is not JSON is a 422 before they run (it cannot try a code). The proof's `t` must be
  0 to 2^53 − 1 (a 422 otherwise), and `devices.fresh` compares without floats, so no time can overflow it. The payload's origin is the first
  `CORS_ORIGINS` entry (the web app's, required in production), `http://localhost:5183` when none is set.
- **The hint** is the code's first **2** characters (`devices.HINT_CHARS`; `pairing_code.hint` is String(2), not §7.3's 4). Admins see it
  in the list, and owners and Photon staff in the audit rows; 4 characters would leave 20 of the code's 40 bits, which the throttles' 9,000
  guesses over a code's life find about 1 time in 117. Two leave 30 bits (about 1 in 119,000). Telling codes apart needs little: at most
  one code waits per user.
- **Suspended organizations.** Making a code is refused (403 `organization_suspended`) also for Photon staff, whom `tenant_ctx` lets change
  things there (§7.4: no new codes). Staff may still link a user while suspended: a link gives no device, and enrolling and codes are refused.
- **Concurrency.** Enrollments, pairings, links and unlinks on one line serialize on a transaction-scoped advisory lock (`hashtextextended`
  of the phone system and user key), so the 10-device cap holds and an unlink removes and audits the link it finds once it holds the lock;
  making codes serializes per organization (the 50 cap and "a new code cancels the earlier one"). A replaced code is audited
  `pairing_code.canceled` with `reason: replaced`.
- **Who writes.** Enrollment and admin actions go through the person's own session (row-level security: `app_device_self_insert`,
  `_team_update`); pairing (no person) and `DELETE /me/devices/{id}` are written as the system. The sign-out filters on `person_id` itself, so
  a person whose access to that organization has ended can still sign out (the audit insert policy needs live access); it is audited with
  `actor_source` `direct`.
- **`app_device` policies, narrower than §8.1.** A signed-out device stays signed out for the app role: `_self_update` and `_team_update`
  both have `USING (… AND revoked_at IS NULL)`, so no UPDATE (and no `SELECT … FOR UPDATE`) reaches a revoked row;
  `DELETE /tenants/{tid}/devices/{id}` answers a revoked device as it is, without locking it. `_self_insert` also needs the person's link
  to that line in that organization (`EXISTS` on `phone_user_link`). `_team` is SELECT only, not FOR ALL: admins add no device (a pairing is
  the system's), and an admin's INSERT would otherwise pass beside the narrower `_self_insert`. vox_system is not held back: P3's hooks must
  revoke only active devices (`revoked_at IS NULL`), as the routes do.
- **Migration extras.** Two more named checks, `ck_app_device_how` (enrolled with PhotonID ⇔ a person and no code; paired ⇔ a code and no
  person) and `ck_app_device_revoked` (revoked exactly when there is a reason), and the indexes `ix_app_device_person_id` and
  `ix_app_device_line`. `ck_app_device_wake` holds only `none`; A3 widens it with push.
- **Throttles** live in `routes/devices.THROTTLES` (`pair_ip`, `pair_all`, `pairing_make`, `enroll`); `conftest.clean()` clears them all.
- **`manage demo remove`** also deletes the demo phone system's `phone_user_link`, `app_device`, `pairing_code` and `gateway_push` rows: a
  demo seeded again has the same phone system id, and they would come back with it.
- **Left for P3** (built there, see P3 "Built"): the immediate push after an enrollment or a revocation (§8.4, a `BackgroundTasks` push in these routes), the revocation
  hooks of §8.5 (until then a person removed by the directory keeps their links and devices), refreshing `app_device.site_id` at
  publish, and on `demo remove` a `DELETE` of the demo's domain on its instance's gateway (when it has one), beside the rows deleted now.
  **For P10:** `GET /tenants/{tid}/devices` is the device list that narrows the "app only" note to people with no active device (§9.6).

### P3: registry, push and revocation (spec §8.4–8.6)

**Files:**
- `api/app/gateway/registry.py` (pure build, seal and hash; CRITICAL).
- `api/app/gateway/client.py` (`HttpGateway`, reusing `app.engine.agent.sign`).
- `api/app/gateway/sync.py` (bump, push, sweep, after_publish).

**Hooks** in `directory/projection.py`, `engine/service.py`, `worker.py` and `dashboard.py`.

**Commands** in `manage.py`: `set-gateway`, `gateway-push`, `gateway-status`, `pairing-code`.

**Fake gateway:** `tests/api/fake_gateway.py`, an `httpx.MockTransport` that verifies the signature with a port of `vox_agent.verify` and opens the seal with the vector algorithm.

**Tests:**
- `tests/api/test_gateway_push.py`;
- `tests/api/test_projection_devices.py`;
- `tests/api/test_registry_publish.py`;
- `tests/unit/test_gateway_registry.py`, where the snapshot validates against `contract/gateway/v1/registry.schema.json`;
- `tests/unit/test_dashboard.py`: `apps` registrations are not counted as desk phones.

**Done when:** `COVERAGE=1 scripts/remote-test.sh` passes, with `app/gateway/registry.py` added to CRITICAL at 100%.

**Built (2026-12-12, branch `a1/p3`).** `app/gateway/registry.py` (CRITICAL), `client.py`, `sync.py` and `hooks.py` (the revocation hooks,
split out of `sync.py`), `app/netaddr.py` (the inside-address rule, moved from `routes/platform.py` and shared), the hooks in the projection,
`engine/service.py`, the device routes and the worker, the `manage` commands, the dashboard filter, `tests/api/fake_gateway.py`, and the
tests the plan lists plus `tests/unit/test_gateway_client.py`. No migration: 0011's columns were enough. Where the build differs from §8.4–8.6,
or settles what they left open:
- **`registry.build(head, users, devices, links, secret_for, key, now) -> (body, content_hash)`**, then `stamp(body, revision, issued_at)`,
  `plaintext()` (compact JSON, `ensure_ascii=False`, as `make_vectors.py`) and `seal()`. `head` carries the instance, phone system,
  organization, domain and status: `active`, or `suspended` for any organization that is not active (a removed one has only tombstones);
  `key` is the gateway secret, for the hash. A device is carried as active while it is not revoked, its user is published, and, when it was
  enrolled with PhotonID, its person is still linked to its line (a paired device needs no link). So a hook that never ran still leaves
  nothing callable that should not be. A credential outside the contract's form (8–128 printable ASCII) is sent as `null`. Lines are sorted
  by user; devices are the active ones, then the tombstones, each sorted by id. A tombstone lasts until revocation plus 30 days (P5 treats one
  past `until` as unknown), and over the 20,000 cap the newest are kept. The build reproduces `samples/registry.1.json` and `registry.2.json`,
  and the seal reproduces `vectors.json` `seal` and `samples/envelope.1.json`, byte for byte. Every mix of devices, links and states passes
  `registry.schema.json` and the contract's reference judge.
- **Due** means `gateway_push.revision > pushed_revision`. `bump` is one upsert (`revision = greatest(revision, pushed_revision) + 1`) and
  takes the row's lock. Instead of a separate advisory lock, `push` locks that row (`FOR UPDATE`) and only then reads, afresh (sessions keep
  rows across commits): the phone system and its instance too, which it had loaded before the lock (a review fix, 2026-12-12). So a change
  committed while a push is in flight leaves the phone system due for the next push, a publish committed while the push waited for the row is
  in that push, and a push that waited behind `set-gateway … off` sends nothing (all tested). Only a phone
  system on an instance with a gateway that was not taken over in place (D11) is ever due. A domain outside the contract's form is never
  pushed: the error is recorded.
- **Timeouts (P1's note):** 2 s to connect and 3 s for each read or write, except a PUT's, which get 3 s plus 1 s per MiB of its body (19 s at
  16 MiB). httpx applies these to each socket operation, not to the whole request (corrected 2026-12-12; this note first said 3 s would cut
  off a large PUT on a slow link, which it would not while bytes keep moving). The extension sizes the gateway's time to answer: its first
  byte waits for it to open, check and store the snapshot. Nothing here bounds a request's total time; see "Left open".
- **Admin URL:** `http(s)://<inside address>:<port>` and nothing else, whatever the scheme: the admin API is never public (§10.2), and a
  name could resolve anywhere.
- **Immediate push:** enrolling, pairing, signing out, an admin's revocation and a link's change (PUT or DELETE) mark the phone system due,
  then push it in a `BackgroundTasks` task. A route that writes through a system session marks it due in that transaction; the others
  (vox_app has no grant on `gateway_push`) mark it due in a system session right after their commit. A failure there is logged, and the
  sweep catches the phone system within five minutes. A push that fails stays due for the worker.
- **Worker:** `push_due` comes first every tick, and runs again after a tick that published, so a user a publish removed loses their devices
  then, not a tick later. A gateway that did not answer (a timeout or a failed connection), or whose stored settings cannot be used, is tried
  once a pass: its instance's other phone systems stay due for the next pass, so a hung gateway costs a tick one timeout, not one per phone
  system, ahead of publishing (a review fix, 2026-12-12; tested). The sweep runs every 300 s. One phone system or instance that fails never holds the others up.
- **Sweep:** as §8.4, and:
  - A gateway whose status names another instance is trusted for nothing: no last-seen times, no idle sign-outs, no pushes.
  - Idle sign-outs happen only after that instance's `seen` was read, so a gateway vox-api cannot reach never makes devices look idle.
  - `last_seen_at` is never set later than now.
  - Device ids and domains vox-api does not hold there are logged as counts.
  - `gateway_status` is `{read_at, status, error?}`, and the last good status is kept beside an error.
- **Hooks** (`hooks.py`; the table in its docstring):
  - **Extra causes:** a role this build does not know (no access) is an access removal, an archived organization (`removed`) is an
    organization removal, and a change between active and suspended marks the phone system due.
  - **Ending a link ends the line:** every active device on it is signed out, paired ones too, as P2's unlink does. A person's own
    devices on lines linked to someone else are signed out as well, without touching that line.
  - **Locking:** one order everywhere, as the routes take them: waiting pairing codes (`FOR UPDATE`, in id order), then the line's advisory
    lock (`hooks.line_lock`, which the routes now call too, so they cannot drift apart), then the device rows, then the `gateway_push` row.
    `org_removed` first took lines, then codes; with a pairing on one of its lines (code, then line) that deadlocked, and Postgres rolled back
    the directory pull (review, 2026-12-12; a two-session test now proves it waits instead).
  - **Order of arrival:** when the directory removes an organization's access rows before the organization, its lines end as
    `access_removed`.
  - **`after_publish`** cancels the codes of users gone first (a pairing holds its code's row while it pairs). It then ends those users'
    lines as `user_removed` (actor `publish`), refreshes `site_id`, and marks the phone system due.
  - **Where it runs:** in `_publish`, and in `_fail` (only marking it due, when the engine was written: extensions written again get new
    SIP passwords). Both run in a savepoint, and a failure is logged and noted on the version; it never undoes a publish the engine holds.
- **Commands:**
  - **`set-gateway`:** the secret is 32 or more printable characters, proved by a signed status whose `instance_id` must be this
    instance's. The device URL is `wss://<host>[:port]/v1/device`, and in production an address that is not global, `localhost` or
    `*.localhost` is refused. Every phone system on the instance is then due.
  - **`gateway-status`:** also stores the status, and lists what each phone system was last sent.
  - **`pairing-code`:** refused when its output is a terminal. It follows the route's rules through the shared
    `routes.devices.issue_code` and is audited as the operator.
  - **`demo remove`:** deletes the demo's domain from its instance's gateway first, when the instance has one.
- **P4's open point, decided: `set-gateway <x> off` is refused while a published user on the instance rings `app` or `desk`**, and the
  refusal names them (§9.6).
  - **Also refused while any phone system on the instance has a version queued or being published** (every phone system, not only the
    ringing ones; `off reset-ring` too). A version compiled while the gateway was on could otherwise finish after it, publishing an
    app-only user on an instance with no gateway (review, 2026-12-12: a probe did exactly that). The check is made first, and again in
    the final transaction, which locks the instance's row (`FOR UPDATE`) and then reads what is published afresh. On the publish side, a
    version in which anyone rings `app` or `desk` reads the instance again as it completes, holding its row (`FOR SHARE`) until it
    commits (`service._still_serves_apps`). So either `off` sees that version ready and refuses, or the version sees the gateway gone and
    fails, the previous version put back. Both are tested.
  - **Why no silent reset:** that would change customers' documents. To stop app calling at once, stop the gateway itself
    (`systemctl disable --now vox-gateway`).
  - **`set-gateway <x> off reset-ring`:** first publishes each such phone system from its published document, with only those users'
    `ring` removed and the draft patched the same way, while the gateway is still on, so no call reaches nothing in between. It stops at
    the first one that does not publish.
  - **Every app device is signed out:** `off` signs out every active app device on the instance (`revoked`, by the operator) in the
    transaction that clears the gateway's fields, because the DELETE tells each device to wipe its key (P5: `signed_out`, close 4410).
    Turned on again, devices enroll again. **Connor: confirm** (§17 #21).
  - **Deleting the domains:** then every domain is deleted, PhotonVox's and any other the gateway lists, with a 409 tried once more above
    the gateway's revision. A domain that could not be reached is listed, with exit code 1 and the advice to stop the gateway.
  - **Deviation from §8.6 ("`DELETE` every domain, then clear the fields"):** the fields are cleared first, in the transaction that signs
    the devices out, and the DELETEs follow. So no push, the worker's or a route's, can put a domain back on the gateway after its DELETE.
    A push that loaded the instance before that commit reads it again under the row's lock, so it sends nothing. The cost: vox-api no
    longer holds the gateway's address or secret, so when a DELETE fails, `off` cannot be run again to retry it. Run again, it answers
    "this instance has no gateway". The gateway keeps serving its devices from disk until it is stopped (`systemctl disable --now
    vox-gateway`, as the command says); after 7 days without hearing from vox-api it takes no new connects (§17 #14). A retryable `off` would keep the secret, with a
    "turning off" marker that `serves_apps` reads as off, until every DELETE lands. It was considered at the review (2026-12-12) and not
    built: it adds a state that a gateway gone for good never leaves, and stopping the gateway is the surer kill switch anyway.
- **Dashboard:** `phones.apps` counts registrations on the `apps` profile, which never make a desk phone online; `web/src/api/types.ts`
  gains the optional field.
- **Left open:**
  - **A direct grant that becomes a partner grant** leaves the person's links in place. P2's `_my_links` already gives such a link
    nothing, and enrolling refuses it, but devices already enrolled keep calling until an admin unlinks them.
  - **`set-gateway` takes a simulated instance too.** The gateway's own instance id is what binds it to one instance.
  - **No request has a total deadline.** httpx limits each socket operation, so a gateway that answers a byte at a time could hold one
    request, and so the worker's tick, for longer than any figure above. The gateway is our own process on an inside address. A hung or
    silent one fails at the next read's limit and is then skipped for the pass. A total deadline would need the request run on a thread of
    its own; not built.

*Done when, as run (2026-12-12):*
- `make test-unit`: 1,249 passed, 3 skipped.
- `COVERAGE=1 scripts/remote-test.sh` on LXC 800 (`VOX_TEST_PROJECT=photonvox-test-p3`): 1,617 passed, 7 skipped (the staging-only tests and
  two existing skips). `check_critical` is at 100% for every CRITICAL module, `app/gateway/registry.py` included, and so are `app/gateway/`
  `sync.py`, `hooks.py` and `client.py`, and `app/routes/devices.py`.
- `make test-web`: `tsc` passes, and 277 tests pass.

*Review fixes (2026-12-12), as above: a push reads afresh under the row's lock; a silent gateway is tried once a pass; the client's
timeouts described as per-operation; `org_removed` takes codes before lines; `off` waits for versions in flight, and a version that rings
anyone elsewhere fails if the gateway went away; the `off` deviation from §8.6 recorded. Each fix has a test that failed on the code
before it. Done when, as run again:*
- `make test-unit`: 1,250 passed, 3 skipped.
- `COVERAGE=1 scripts/remote-test.sh` on LXC 800 (`VOX_TEST_DIR=/root/vox-test/p3`, `VOX_TEST_PROJECT=photonvox-test-p3`, a run with its
  own network and database): 1,627 passed, 7 skipped. `check_critical` is at 100% for every CRITICAL module. `app/gateway/` (all of it),
  `app/engine/service.py` and `app/routes/devices.py` are fully covered; `app/manage.py` is at 99% (`demo remove`'s gateway-error path,
  a new `set-911` location and `__main__`).
- `make test-web`: `tsc` passes, and 277 tests pass.

### P4: where calls ring (spec §9)

**Done when:**
- `make test-unit` passes, and `api/tests/golden/small-office.plan.json` is **unchanged byte for byte**.
- There is a new golden `api/tests/golden/app-users.plan.json`, and `test_compiler.py` has cases for `app` and `desk`.
- `test_engine_build.py` asserts the `dial_string` for each value, its absence on adopted targets, and the `check_dial_string` refusals.
- `COVERAGE=1 scripts/remote-test.sh` passes with `validate`, `compile` and `fusionpbx` at 100%.
- `make test-web` passes.
- The Users page screenshots at 1440×900, 820×1180 and 390×844 have been looked at.

*(Built 2026-12-11, branch `a1/p4`; review fixes the same day.)* L0 read the template first (SPIKES §2e), so `APP_DIAL_STRING` has no placeholder and no test is skipped. §9.6 lists what the build changed from §9, including the gate on a gateway, the 911 call-back rule, and the ring-group and page gap left open for L2.

### P5: vox-gateway core (spec §10.1–10.4, 10.7–10.9)

Covers config, protocol, devauth, registry store, admin API, sessions, limits, TURN, logs, status and the push hook.

**Done when:**
- `make test-gateway` passes under `-race`.
- `gateway/scripts/cover-gate.sh` (which parses `go tool cover -func`) shows **100.0% statements** for `internal/devauth`, `internal/registry` and `internal/limits`, and for `internal/session/revoke.go`.
- The fuzz targets `FuzzDecode`, `FuzzParseSPKI`, `FuzzVerifyConnect`, `FuzzSignatureHeader` and `FuzzOpenRegistry` each run 30 s with no finding.
- `govulncheck ./...` is clean, or recorded as open if it cannot be installed pinned under `~/.local`.

**Built (2026-12-11, branch `a1/p5`).** `gateway/internal/{config, devauth, registry, admin, session, limits, turn, status, logx, push}` and
`cmd/vox-gateway` serving them; the done-when results are below. Where the build settled or changed §10:
- **The seam for P6.** The hub hands every call message to a `session.Engine` (`internal/session/engine.go`: `Attach`, `Detach`, `Calls`,
  `Handle`, `Revoke`, `LineReason`, `Changed`), and the engine calls `Hub.CallsEnded` when a device's calls end. `NoEngine` stands in: every
  line is `unavailable` with `engine_unavailable`, every call message gets that error. Requests are handled in order by one worker per session
  while its reader matches acks, so `Session.Request` may wait on the device from inside `Handle`. P6 also takes over the status's `fs` and
  `calls` (zero in `cmd/vox-gateway/serve.go` until then) and admits calls with `limits.CallLimits`.
- **Limits after the upgrade.** The subprotocol (400), the Origin (403) and the drain (503) are refused before the upgrade. A blocked address,
  30 upgrades a minute, 20 sockets per address and `MAX_SESSIONS` are refused just after it, with close 4429, so a device can read the code
  (a browser cannot see an HTTP status). More than 64 queued requests also closes 4429.
- **Close codes.** Any failure before `ready` (a frame that fails `Decode`, such as a DER `sig`, or a first frame that is not `connect`) is
  4401, like a bad signature. After `ready`, a frame that fails `Decode` or is binary closes 4400. A socket silent for 60 s is dropped without
  a close handshake. The line is computed again on every ping and sent when it changed (the registry went stale, the engine lost the line),
  not only at connect.
- **`signed_out` reasons.** The registry does not say who signed a device out, so a tombstone gets `signed_out` and a device gone from the
  registry (its domain deleted, its line removed) gets `removed`; `revoked` is never sent. A tombstone past its `until` counts as unknown
  (4401). A push's reconcile (`Hub.Changed`) runs beside the admin API's answer, so a slow device never holds a push up.
- **Where revocation is checked** (review, 2026-12-12). `connect` looks the device up before the session is registered, so a push that
  lands in between lists the domain's sessions without it. The session is therefore checked again just after it is registered (a device
  signed out meanwhile gets `signed_out` and 4410 in place of `ready`), on every request, and on every ping, so a revocation whose
  `Changed` missed a session is applied within one ping (25 s) even to an idle browser. A `line` frame never goes out before `ready`: a
  change found while connecting is in `ready` itself.
- **What the engine is told, in order.** `Attach`, `Detach` and `Revoke` for one device never run at once and arrive in the order the hub's
  sessions changed (a lock per device, striped). A session replaced or closed before it reaches `Attach` is never attached, and `Detach`
  follows only an `Attach`. When a session is attached while revoked (an emergency call kept, D15), P6 takes over its calls and registers
  nothing (`internal/session/engine.go`).
- **`GET /v1/devices/seen`** answers *now* for a device connected at the time, else when its last session ended, so P3's 30-day idle sweep
  never signs out a browser that has stayed connected (§6.4).
- **Registry store.** `GET /v1/registry` lists the snapshots held, not a DELETE's kept revision or a file that did not open. A file that does
  not open at start keeps its revision when the envelope or DELETE body can still be read, so no older push is taken. The status's
  `registry.devices` counts active devices. The max-silence clock survives a restart: the last admin contact is kept in
  `$STATE_DIRECTORY/last-contact` at most once a minute; a gateway never contacted counts as stale.
- **Admin API.** The header, a nonce already used and the route are judged before the body is read, and those refusals close the
  connection, so net/http never waits for a body. The previous secret verifies a signature too, as it opens a seal. A header with a key
  twice is refused (vox_agent takes the last). A domain in the URL that is not in the contract's form is 400 at `/domain`.
  - *Memory (review, 2026-12-12).* Only a PUT may carry 16 MiB; a DELETE body is at most 4 KiB and a GET carries none (413 before
    anything is read). At most 16 requests are served at once (503 beyond, as vox_agent's `MAX_CONNECTIONS`), and PUT bodies are read and
    applied one at a time, so a client that can only make a plausible header can no longer fill memory (the reviewer's 24 parallel
    16 MiB PUTs peaked at 587 MiB of heap before the change and 82 MiB after, the test's own 16 MiB buffer included).
  - *Domain length.* The contract allows 253 characters, but a domain's file `<domain>.json` is written as `<domain>.json.tmp` first and a
    file name holds 255 bytes, so the gateway keeps domains up to 246 characters and refuses a longer one with 400 at `/domain`
    (`registry.MaxStoredDomain`). vox-api's domain names are at most 200, so no real push is refused; the contract's `maxLength` is the
    lead's to lower or keep.
- **Configuration.** Any `VOX_GATEWAY_` variable the gateway does not know refuses to start, so a credential in the environment (or a
  misspelling) is never ignored. A credential file is one line (a final newline is dropped) of 32 or more characters with no control
  characters; `turn-secret` and `agent-secret` are required, as the table says. Defaults where the plan's value holds everywhere:
  `FS_WS ws://127.0.0.1:5091`, park `*5900`, pickup `*{slot}`, TURN TTL 4 h, max silence 168 h, drain 300 s, 5000 sessions, `info`;
  `RUNTIME_DIRECTORY` defaults to `/run/vox-gateway`. `vox-gateway -check` checks the configuration and the TLS pair without serving (for
  P9's installer).
- **Emergency numbers** are also recognized after a leading feature code (`*67911`); the match stays broad and never changes a route.
  (P6 review, 2026-12-12: D15's "never cut" uses a narrower match, `Emergency.Kept`; §10.7.)
- **Both listeners speak HTTP/1.1 only** (WebSockets upgrade over it), which keeps the HTTP/2 server off the public port.
- **Open for P9: certificate renewal.** systemd copies `LoadCredential=` files once, at start, so the 60 s mtime reload sees a renewal only
  if the unit reads `tls.crt` and `tls.key` from a path systemd does not snapshot (for example `BindReadOnlyPaths=`); otherwise a renewal
  needs a restart in a quiet window. *Settled by P9b (§12.5 as built): the unit loads the pair with `LoadCredential=`, so a renewal is a
  restart, `gateway/install.sh … --when-idle` (the same build is fine).*
- **govulncheck: met on 2026-12-12** after D18 moved PhotonVox to Go 1.27.5 (`No vulnerabilities found`). On go1.27.4 it reported GO-2026-7052 (net/http http2) and GO-2026-7038 (encoding/json), both reachable and fixed in 1.27.5.

### P6: vox-gateway SIP, calls, fake FreeSWITCH and testbed (spec §10.5–10.6, 10.10)

**Done when:**
- every scenario in §10.10 passes under `-race`;
- the canary sweep (no SIP password, `a=fingerprint`, `a=candidate`, `Authorization` or TURN credential in any device frame or log line) holds across all of them;
- `gateway/scripts/build.sh` gives the same SHA-256 twice;
- `govulncheck` is clean, and `make test-calling` runs P7's e2e test against `vox-gateway-testbed` (§11.6) and passes.

**Built (2026-12-12, branch `a1/p6`).** `gateway/internal/sipua` (the SIP user agent), `internal/calls` (the call table, the hub's
`session.Engine`) and `internal/agentclient` (vox-agent's `live`), wired into `cmd/vox-gateway`; `internal/fakefs` and
`internal/fakedevice` (test code only); `cmd/vox-gateway-testbed` (§11.6's interface); `gateway/scripts/build.sh`. Where the build settled
or changed §10.5–10.6 and §10.10:
- **sipua uses sipgo's transactions, not its dialog caches.** The dialogs are the gateway's own (`Dialog`, `Incoming`, `Outgoing`), so
  every request is built from fixed fields. Every request leaves through one choke point (sipgo's `Client.TxRequester`), which sets WS and
  FreeSWITCH's address whatever the Request-URI says, and every remote target is pinned as spike 2b's `pin()` did. sipgo's own log lines
  go through logx's redaction at Warn and above; there is no SIP trace.
- **A lost connection is seen at once.** The WS dialer is the gateway's, so a failed read marks the link down. The gateway then redials
  (an OPTIONS, 0.5 s doubling to 10 s) and sends every registration again, paced. Calls up are not ended by a reconnect. The link is up
  only once FreeSWITCH answers that OPTIONS over the new connection, never at the TCP connect, so a FreeSWITCH that takes the connect but
  never answers (a hung sofia, the wrong port) reads as down and no line flaps (review, 2026-12-12). A request in flight on a connection
  that is lost fails at once (its context is the connection's), so a REGISTER whose 200 the drop swallowed is sent again with the rest
  when the link returns, not 10 s later (review, 2026-12-12: a flake of the reconnect tests, about 1 in 20 runs under load, in the first
  build too).
- **Pacing is per registration, not per REGISTER request** (review, 2026-12-12; an earlier note said otherwise). One registration starts
  per 20 ms across the instance (50 a second, §10.5). Each is a REGISTER and, after its 401, the digest REGISTER at once, so FreeSWITCH
  sees up to 100 REGISTER requests a second during a mass re-register; L1 and L2 count with that (§12.8 item 7). The digest does not wait
  for a turn of its own: every queued device takes its turn when it is queued, so after a reconnect of 5,000 devices a digest's own turn
  would come up to 100 s after its challenge, past the life sofia gives a nonce.
- **Registrations.** A device is registrable while connected and for 60 s after (D12), on every platform in A1 (`wake` is none), when
  its line has a credential, does not ring desk only, and the device is not signed out. A 403, or a credential challenged again, is
  `credential_refused` and is tried again after 5 minutes. No answer or a 5xx is tried again after 30 s. A refresh comes at 240 s ±10%,
  sooner when FreeSWITCH grants less than 300 s. A renumbered line's old binding is removed (Expires 0, the same Call-ID) before the new
  one is taken.
- **A line's state reaches the device at once.** The engine calls the new `Hub.LineChanged` when the link to FreeSWITCH comes or goes, or
  a registration is refused or taken, rather than leaving it to the next ping (25 s).
- **Incoming calls.** A ring's `from` reads the display name's quoted pairs first (sipgo leaves `\"` as it came), so every `callers`
  vector rings with exactly its `from` when the name crosses the wire as a quoted string. An INVITE whose offer the contract would refuse
  (none, no `v=0`, too long) gets 488. Auto-answer markers (D16): `Call-Info` with `answer-after`, an `Alert-Info` naming intercom or auto
  answer, and `Answer-Mode`/`Priv-Answer-Mode: Auto` (RFC 5373). `Pusher.Wake` is called for a device that is not connected, and the
  INVITE gets 480 whatever it answers (A3 holds the call there).
- **`call_gone` for a call that ended** (review, 2026-12-12). The engine remembers each device's 16 most recent ended calls for 2 minutes,
  so a request for one (`answer` after FreeSWITCH's CANCEL won, as §6.2 says, and also `decline`, `cancel`, `bye`, `reoffer`, `dtmf`,
  `transfer` and `park`) gets `call_gone`. Another device's call id, or one the device never had, is still `unknown_call`, so ids cannot be
  probed. A `call` that reuses an ended call's id is placed again, as before (§11.6).
- **Outgoing calls.** While the registry is stale, ordinary calls get `line_unavailable` (an emergency number still goes). A line with no
  credential gets `line_unavailable` for every number, 911 included: without the credential the INVITE cannot be authenticated, and the
  app's emergency handling (§11.6) takes over. A `call` whose `call_id` the device already holds is acked again with no second INVITE. A
  `bye` on a ringing incoming call declines it (603), and on an outgoing call still being set up cancels it. A `cancel` that crosses the
  answer is ended with BYE.
- **An answer and a BYE that cross** (review, 2026-12-12). FreeSWITCH may hang up as soon as the gateway ACKed its 200, before the engine
  recorded the answer. Each call has an order lock: the answer is recorded and told, then the BYE's handler ends the call; or the BYE
  ends it first, and the answer only forgets its dialog. So `answered` never follows `bye`, and no dialog is left in the user agent. An
  incoming call holds the lock from its 200 until its dialog is recorded.
- **A device's re-INVITE outlives its request** (review, 2026-12-12). `reoffer` (hold, resume, ICE restart) waits for FreeSWITCH as long as
  the device's request may, but the transaction runs under the user agent's context, up to 32 s: when the session closes or its time is up
  first, a 200 that comes later is still ACKed. Without the ACK, FreeSWITCH would end the call (RFC 3261 §13.3.1.4), an emergency call too.
- **`#` in a number** is `%23` in the Request-URI, the To and a Refer-To (RFC 3261 §25.1's `user` has no `#`; sipgo writes a user part as
  given). L1 checks that sofia hands the dial plan `#` (§12.8 item 17).
- **Errors from SIP:** 481 is `call_gone`; 486, 491 and 600 `busy`; 408 `timeout`; 5xx `engine_unavailable`; anything else
  `not_allowed`, each with its `sip_status`.
- **Transfers.** A NOTIFY's `transfer_progress` is sent before its 200, so the next NOTIFY's never overtakes it. Attended transfer's
  Replaces is `<B's Call-ID>;to-tag=<FreeSWITCH's tag>;from-tag=<the gateway's>`, because RFC 3891 §3 matches them as an incoming
  request's tags; it is escaped inside Refer-To, whose user part is B's far end normalized like a caller's number.
- **Park and pickup.** Park compares `live.parked` by lot key before and after its REFER; the slot is null when the agent cannot be read,
  or when no new call or more than one appears. Pickup dials the slot's own lot key when `live` lists one that starts with `*`, else the
  pickup template (§12.4: the lot key's form is L1's to settle).
  (Branch `a1/park`, 2026-12-12, the §12.7 finding and its review: FreeSWITCH BYEs the parked leg as soon as it takes the park, before the
  slot shows up in `live`. The device hears that `bye {transferred}` at once and the slot in the park's ack after it, and
  `@photonvox/calling` waits for the ack in `ending` (§11.6). A first fix held the bye until the ack; the review found the call then sat
  silent for the whole look, and a session that dropped meanwhile never heard the bye, so the bye is held only while the REFER is
  unanswered (below). fakefs puts a parked call in the lot after its BYE, as FreeSWITCH's transferee reaches `valet_park` only then
  (`SetParkDelay` makes it later still), records whose call each slot holds, and can answer a REFER slowly (`SetReferDelay`).
  `internal/calls/park_test.go` holds each case.)
- **Parks in a domain take turns** (review, 2026-12-12). Two parks that looked at the lot at once each took the one new key for their own,
  so a device could be shown, and pick up, another device's caller. A park now holds its domain's turn from its look before the REFER to
  its answer, and answers null when one new key appears while the call of an earlier park that gave up may still arrive (for `ParkWait`
  after it gave up). **Open for L1:** `live` names no call, so a desk phone's park in the same moment can still be taken for the app's.
  Tying a lot entry to the gateway's dialog (vox-agent reporting what of the parked channel names its transferor, matched against
  FreeSWITCH's channel for the gateway's Call-ID) needs FreeSWITCH's facts, §12.8 item 18.
- **A park's budget** (review, 2026-12-12). A park's ack goes out within `ParkBudget` (6 s) of the request's arrival, counting the time it
  waited behind the device's earlier requests (`Session.Queued`): a park behind a hold FreeSWITCH answered after 7 s was acked after 10 s,
  past the device's wait. The look at the lot is cut short to fit, and a park that cannot have its turn with a third of the budget left is
  refused (`timeout`) without a REFER.
- **A BYE while a REFER is out** (review, 2026-12-12). When the far end hangs up as a transfer or park begins, FreeSWITCH's BYE comes while
  the REFER is unanswered, and the REFER then fails (481). The BYE still ends the call at once, but the device's bye waits for the REFER's
  answer, which says what it was: `transferred` when it was accepted, else `remote_hung_up`. Before, it was told `transferred`, so the call
  ended as parked or transferred.
- **An emergency call is never parked nor transferred** (review, 2026-12-12), blind or attended, either call of the pair: `not_allowed`,
  and no REFER. Only the web page hid the buttons before; `@photonvox/calling` refuses them too (§11.6).
- **Emergency calls** are never ended by the gateway: not by revocation, the grace, a `resume` that leaves them out, nor a drain. Which
  calls count is narrower than the limits' match (review, 2026-12-12): only what FreeSWITCH's locked emergency route takes, 911 or 933
  after an optional 8 or 9 and an optional feature code of `*` and two digits, plus `VOX_GATEWAY_EMERGENCY` (`limits.Emergency.Kept`).
  vox-api lets 112, 1911 to 7911 and 1933 to 7933 be extensions, so with the broad match a signed-out device on a call to one of them kept
  the call, its session and its TURN credentials as long as it liked. Such a call still bypasses the limits and the drain refusal (§10.7).
  At the end of a drain every other call is hung up with `bye {shutdown}`, then every device is unregistered.
- **gobwas/ws v1.5.0** (v1.6.1 since 2026-12-23, December audit DEP-9). govulncheck found GO-2026-6940 (an unbounded allocation from a peer-declared frame length) reachable through
  sipgo's WS transport in v1.3.2, sipgo's own requirement. The module now requires v1.5.0 (released 2026-11-03), and govulncheck is clean.
- **fakefs** is sipgo's own WS server on a loopback listener, not an `httptest` server: sipgo serves a `net.Listener`. It matches an ACK by
  CSeq and its own To tag, never by Call-ID alone, so the ACK of a 407 does not pass for the ACK of the 200 that follows it (review,
  2026-12-12: `Leg.Acked` could close, and fakefs stop sending its 200, before the gateway had ACKed it). A fork records every status it
  got, because sipgo's own 100 Trying can land after the gateway's 180, and its CANCEL waits until its INVITE went out: one issued after
  the device rang but before the fork's goroutine recorded the INVITE was dropped, and the call rang to its end.
- **The canary sweep, as read.** A device frame carries SDP (`a=fingerprint`, `a=candidate`) in `sdp` and a TURN credential in
  `ice.servers[]` by design. So the sweep, run at the end of every scenario's bed, holds that no frame carries a SIP password, an
  `Authorization`, `WWW-Authenticate` or `Proxy-Authenticate` header, or a digest, and no TURN credential outside `ice`. It also holds that
  no log line carries any of those, any SDP (fakefs's and the device's fingerprint, candidate and ice-pwd canaries), a TURN credential, or
  the gateway, TURN or agent secret.
- **Scenario 20 (200 devices)** measured about 115 KiB of heap per device, for the gateway, fakefs and the fake devices in one process. The
  swarm dials from 127.0.1.x, because the gateway allows 20 sockets per address; L2's swarm on LXC 800 needs the same, or several hosts.
  L2 measures the gateway alone.
- **Open for L1 and L2:** §10.5's fallback of one WS connection per device is not built. A `wss://` `VOX_GATEWAY_FS_WS` (§12.8 item 1's
  fallback) needs a pinned certificate, so the gateway refuses to start with one.
- **Done-when results (2026-12-12):** `make test-gateway` passes (vet, `-race`, the 100% gate); every §10.10 scenario is a test in
  `internal/calls/scenarios_test.go` and passes under `-race`; `scripts/build.sh` gave the same SHA-256 twice; `govulncheck ./...` found no
  vulnerabilities; `make test-calling` built the testbed and P7's e2e test passed against it.
- **Review fixes (2026-12-12).** The first build's claim that five repeated runs passed did not hold on a loaded runner: `-race -count=5`
  found a data race (a call's log line read the device record, which a dial rewrote under the lock) and three flaky scenarios. Scenario 11
  sent its attempts faster than the session's own limit of 20 messages a second (burst 40), so the socket closed 4429 before the call
  limit refused; its attempts are now spaced and it checks that `rate_limited` never appears. Scenario 14 judged the pacing by gaps between
  arrivals at fakefs, which a loaded host compresses; it now checks that the k-th REGISTER came no sooner than k turns after the link was
  up. Scenario 2 waited for 180 as the fork's last status. The fixes, with a test each that fails on the first build, are the notes above
  marked "review, 2026-12-12", plus `internal/calls/edges_test.go` and §10.10's gaps: an INVITE to an unknown or malformed contact gets 404
  (scenario 3), and a line turned desk only is unregistered with no reconnect. After the fixes, `-race -count=10` on `internal/calls`,
  `internal/sipua`, `internal/fakefs` and the testbed, run at the same time as `-race -count=5 -cpu 1,2` on `internal/calls`, found two
  more flakes, both in test code (fakefs dropped a CANCEL sent before its fork had recorded the INVITE; a new test read fakefs's ACK count
  too early), now fixed. Run again, both passed, with the host's load average between 3 and 5; the review's failures came at about 25,
  which this lane did not recreate on a shared runner. `-race -count=15 -cpu 1,2` of scenarios 2, 11 and 14 and the re-INVITE test
  passed 150 runs of 150. The whole suite as `make test-gateway` runs it (`go test -race ./...`) then failed 2 runs of 7: both with the
  reconnect flake (scenario 14 once, sipua's reconnect test once; fixed, see "A lost connection"), and the first also with
  `cmd/vox-gateway`'s `TestServeEndToEnd` after 5.1 s. That failure's message was lost, and the test passed its 79 runs since (65 of them
  alone while other packages loaded the host), so its cause is **open**. After the reconnect fix the whole suite passed 8 runs of 8.

**P6b: gateway and calling follow-ups from L2 (built 2026-12-12, branch `a1/p6b`).** What L2 on CT 610 left open (SPIKES §2f), and the
tests the domain fix of commit b405461 lacked:
- **Transfer results.** L2 found the gateway acking ok on the REFER's 202 for a blind transfer to a premium number that the engine then
  refused (proof 13). The ack is now the transfer's result: `{}` only on a 2xx in the final NOTIFY's sipfrag, matched to its REFER by the
  Event's `id` (the REFER's CSeq, as FreeSWITCH writes it); a failure is its status as an error (`sipError`: 403 `not_allowed`, 486
  `busy` and so on), or `call_gone` with the status when FreeSWITCH had hung up the call meanwhile; no result is `timeout`. The REFER and
  the wait end within `Timings.TransferBudget` (9 s) of the request's arrival, counting its time behind the device's other requests, as a
  park's do. Blind and attended alike. An emergency call is still refused before any REFER. Park is unchanged: its ack is its slot.
- **FreeSWITCH's BYE and the result.** The BYE of the transferor still ends the call at once, but the device's bye is now held until the
  result (before, only until the REFER's answer): `transferred` when the transfer was done, or when nothing said it failed;
  `remote_hung_up` with the status when it failed. It goes out before the ack. While the transfer waits, the dialog stays open for its
  NOTIFYs, because sipgo hands each request its own goroutine and the result may be read after the BYE. After the BYE, the result is
  waited for at most `TransferAfterBye` (2 s). sipua now takes in-dialog requests other than a re-INVITE whatever their CSeq order. It
  used to refuse an older one with 500, which lost the result. After a 2xx result the transferor's call ends: FreeSWITCH's own BYE
  normally follows at once, and if none comes within `TransferHangup` (1 s) the gateway sends one (RFC 5589 §6.1).
- **Review fixes (2026-12-12).**
  - *FreeSWITCH's BYE is recorded before its 200.* The handler answered 200 first and recorded the BYE only after the call's order lock;
    a failure result read in that gap (fakefs, and FreeSWITCH, may send it once they have the 200) found the call up, so the ack was
    `not_allowed` and the bye came after it as a plain `remote_hung_up`, and the device never heard `call_gone`. The review's runs of
    `make test-gateway` failed this way 1 in 3 under load. The BYE is now recorded (`hungUp`, and the held bye) before the 200, and a test
    holds the call's order lock across the transfer to stand for the gap; it fails every time on the first build. When FreeSWITCH's BYE
    comes just after the result was read, its handler tells the bye, and the ack waits for the call's end (at most `TransferHangup`), so
    the bye still comes first.
  - *No result, the call still up:* the call is the device's again, so a later BYE is the far end's (`remote_hung_up`). It used to stay
    marked as transferring, and an ordinary hang-up minutes later was told `transferred`. The REFER is kept as late (up to 4 a call): its
    2xx after the ack hangs up the transferor as above, and its other NOTIFYs are not the progress of a transfer made since. Before, an
    earlier REFER's late failure was told as the next transfer's progress and cleared its transferring, so the next transfer, done, ended
    with `bye {remote_hung_up}`.
- **@photonvox/calling** (§11.6): a failure's progress waits for the ack while the ack is due. A bye other than `transferred` while the
  result is awaited ends the call with `transfer_failed {error: call_gone, sip_status}`. The call then leaves the call list at once, so the
  web page says it in Recent calls: "The transfer didn't go through. The call had already ended." (review, 2026-12-12: Recent calls read
  "They hung up.", and the live card that shows notices was gone; `endText` now gives that notice, and web/'s fake gateway acks a
  transfer on its result, as the gateway does).
- **What FreeSWITCH reports** (read in FreeSWITCH 1.10.12's source, `sofia.c`, `mod_sofia.c`, `switch_core_state_machine.c`; not seen on
  CT 610). Its blind transfer (`sofia_handle_sip_i_refer`) sends `SIP/2.0 200 OK` as soon as it hands the transferee to the dial plan,
  before the dial plan runs, and hangs up the transferor (`BLIND_TRANSFER`). **So proof 13's premium transfer still reads as done with
  this change alone:** the engine refuses the number after it reported 200, and the device ends as `transferred`. Only the profile
  setting `confirm-blind-transfer` (or the channel variable `confirm_blind_transfer`) makes FreeSWITCH report the dial plan's outcome. It
  then parks the transferor and sends 200 once the transferee is bridged (the target answered). It sends 403, or the target's failure
  status, when the dial plan ends without a bridge or finds no route, and gives the transferee back to the transferor (`intercept`).
  With confirm-blind-transfer, a 200 leaves the transferor parked (`park_timeout` 600 s; FreeSWITCH never hangs it up), so the gateway
  hangs it up itself (below). Caveats before the `apps` profile uses it, open for the lead (§12.8 item 19):
  - a dial plan that ends in `hangup` (the locked block route's `CALL_REJECTED`) sends no result at all, so the transferor stays parked
    until its `park_timeout` of 600 s, and the gateway acks `timeout` at 9 s with the call still up and silent (the user hangs up);
  - a transfer to a phone that rings reports when that phone answers, often after the gateway's 9 s, so it acks `timeout` though it may
    still go through. If it does, the late 200 makes the gateway hang up the parked transferor and tell `bye {transferred}` (review,
    2026-12-12: an earlier note said FreeSWITCH's later BYE would be told `transferred`, but FreeSWITCH sends none for 600 s);
  - the wait holds the device's session worker, which takes its requests one at a time, for up to the 9 s budget: a 911 `call`, a `bye`
    or an `answer` sent meanwhile waits behind it (review, 2026-12-12; a park's look already does this, for up to 6 s). With FreeSWITCH's
    default the result comes at once and nothing waits. Before confirm-blind-transfer is adopted, an emergency `call` (and ideally a
    `bye`) should skip the queue, or the transfer should wait for its result off the worker. *Resolved in P6c: an emergency call and every
    later request of it take a lane of their own, and the `apps` profile sets confirm-blind-transfer.*
- **The line's domain (commit b405461) now has tests.** fakefs addresses an INVITE to a device as FreeSWITCH does: the Request-URI and To
  are both the contact, on 127.0.0.1. Before, it put `<ext>@<domain>` in To, so the dialog named the domain and no test could see the bug.
  Its REFER acts on Refer-To's user only, in the call's own domain (FreeSWITCH's `${domain_name}`), never Refer-To's host.
  `internal/calls/domain_test.go`: park, blind and attended transfer of a call FreeSWITCH sent use the line's domain, and a park finds its
  slot when the lot fills 3 s after the transfer, with the gateway's own timings (a 6 s look in a 9 s budget). Both tests fail with the
  dialog's host. `sipua.Dialog.Domain` is gone, since it named 127.0.0.1 on such a call.
- **The FreeSWITCH link's failures are logged** (SPIKES §2f): `fs_unreachable` (Warn) with FreeSWITCH's address, a reason (`refused`,
  `timeout`, `reset`, `lost` or `error`), the error's text (it carries no credential, and goes through logx's redaction) and the attempts
  failed since the link was last up. The first is logged at once, then at most one a minute (`sipua.Timings.LogEvery`). `fs_connected`
  then gives `after_failures` and `down_s`.
- **fakefs and the testbed.** NOTIFYs say `Event: refer;id=<CSeq>`; new: `SetReferFinalDelay`, `SetReferByeFirst`,
  `SetReferResult(0)` (no outcome), `SetReferResultFor`, `NewAt`, `Leg.Prepare` and `Leg.Send`. fakefs's blind transfer is FreeSWITCH's
  default (review, 2026-12-12: it sent a 180 sipfrag, which FreeSWITCH never sends, and reported the target's failure, which only
  confirm-blind-transfer does): a 100 Trying (sofia-sip's own NOTIFY after the 202, not read on CT 610), then 200 at once whatever the
  target does, then the transferor hung up. `SetConfirmBlindTransfer` gives confirm-blind-transfer's: the target's outcome, none for 0,
  and the transferor kept (it replaces `SetReferKeepsTransferor`). An attended transfer reports `SetReferResult` either way.
  `transfer_test.go` pins proof 13 as staging runs it today: a transfer to a number the engine refuses is acked ok and ends as
  `transferred`. The testbed's fakefs runs with confirm-blind-transfer, so it reports a transfer to its `-refuse` number (default
  9005550100) as refused (403), naming it in `VOX_TESTBED` (`refuse`); P7's e2e test has such a transfer refused with the call kept, then
  one that goes through. Both model a profile setting the `apps` profile does not have yet (§12.8 item 19).
- **Done-when results (2026-12-12):** `make test-gateway` passes (vet, `-race`, the 100% gate), twice, and `go test -race -count=3 ./...`
  passed; the new tests passed `-race -count=8` (`internal/calls`' transfer, park and domain tests with scenarios 6 and 7; all of
  `internal/sipua`). `make test-calling` built the testbed and passed, its e2e test against the testbed included (3 of 3: the call, the
  transfers, the park); `~/.venvs/photonvox/bin/python -m pytest engine/tests -q` passed (134); `govulncheck ./...` (v1.10.0, Go 1.27.5)
  found no vulnerabilities. web/'s type check and tests also pass. Nothing ran on staging: proof 13 waits for the lead (§12.8 item 19).
  After the review fixes (2026-12-12): `make test-gateway` passed 3 runs of 3 in a row (load average 4 to 6, the engine's tests running
  beside them); `-race -count=8` of `internal/calls`' transfer, park and domain tests with scenarios 6 and 7, and of `internal/sipua`,
  `internal/fakefs` and the testbed, passed; `-race -count=20 -cpu 1,2,4` of the four new or changed transfer tests passed (240 runs).
  The four tests that pin the gateway fixes fail on the first build (the order-lock test with exactly the review's
  `[progress trying progress failed ack not_allowed 403]`), and the page test fails without `endText`'s fix. `make test-calling` passed
  (1053 tests, the e2e test against the testbed 3 of 3), `make test-web` passed (493), the engine's tests passed (134), `govulncheck`
  found no vulnerabilities, and `scripts/build.sh` gave the same SHA-256 twice. Open: the transfer's hold on the session worker (above;
  §12.8 item 19); resolved in P6c.


**P6c: emergency calls never wait; confirm-blind-transfer; stale presence (built 2026-12-12, branch `a1/p6c`).** What P6b's caveats
(§12.8 item 19) and P11's open item left:
- **An emergency call never waits behind the device's other requests.** The session's worker takes a device's requests one at a time,
  and some wait on FreeSWITCH or vox-agent for seconds: a transfer's result (with confirm-blind-transfer until the target answers, up to
  the 9 s budget), a park's look at the lot (up to 6 s), a re-INVITE (8 s), a cold presence watch (500 ms), a pickup's read of the lot
  (1 s). A session now has a second lane (`Session.urgentLane`): a request naming a call goes to an urgent worker when the engine says it
  is an emergency call's (`Engine.Urgent`, new in `session.Engine`: a `call` to a number FreeSWITCH's emergency route takes, D15's narrow
  `Kept`, so 911 and 933 alone, after an outside-line 8 or 9, or after `*NN`, and `VOX_GATEWAY_EMERGENCY` as listed; or a request naming
  a call the engine holds as one, one a newer session resumed), and so does every later request naming that call (the session remembers
  its 32 newest), so one call's requests keep their order on one lane. `ice` takes that lane too: it waits on nothing and changes
  nothing, and the browser client asks for fresh TURN servers before it makes a call's offer when its own are older than 90% of their TTL
  (`iceConfig`), which would otherwise have put a 911 call behind a transfer. Every other request keeps the worker's single order, exactly
  as before.
  - *Why a lane and not acks off the worker:* producing transfer and park acks off the worker would have reordered a call's own requests
    (a `bye` sent while its park is out is answered after the park, `park_test.go`) and still left a re-INVITE or a slow agent read in the
    911 call's way. The narrow match, not the limits' broad one (review, 2026-12-12; as built first, the broad one): 112, 1911 to 7911,
    1933 to 7933 and `*NN` before one of them may be colleagues' extensions (vox-api reserves only the N11 codes, 933 and 988, and numbers
    new extensions from 100, so an organization's 13th is 112), and a call to one can be held, transferred and parked. On the urgent lane
    those waits held up a real 911 call sent meanwhile (the review's probe: 4.0 s behind a transfer of a call to 112, 2.0 s behind a park,
    3.0 s behind the hold `@photonvox/calling` sends before every dial). A `Kept` call is never transferred or parked, so the only wait on
    the lane is an emergency call's own re-INVITE. The broad match still lets such a call past the limits and the drain (§10.7).
  - *What changes for a device:* it may get a 911 call's ack, or an `ice` ack, before the ack of a transfer it sent first; one call's
    acks, and every other request's, keep the order sent (the calling contract's README, "The order of a device's requests").
  - `Session.Queued()` became `session.Queued(ctx)`, per request, since two workers answer at once. `dial` counts the device's calls again
    under the engine's lock before it records a new one (the bound of 16, the cap of 3 for ordinary calls), since two lanes may place
    calls at once. The urgent inbox holds 16; a full one closes 4429, as the worker's does.
- **The `apps` profile sets `confirm-blind-transfer` = `true`** (§12.1's table; `engine/apps_profile.py`, staging and production; an
  internal that sets it otherwise is overridden; the render's invariants and `verify-db` refuse rows without it). What FreeSWITCH 1.10.12
  then does, read in `sofia.c` (`sofia_handle_sip_i_refer`), `mod_sofia.c` (`SWITCH_MESSAGE_INDICATE_BLIND_TRANSFER_RESPONSE`),
  `switch_core_session.c`, `switch_core_state_machine.c`, `switch_ivr.c` and `mod_valet_parking.c`: it parks the transferor
  (`park_timeout` 600 s) and sends the transfer's 200 when the transferee is bridged, or its failure (403, or the target's status) when the
  dial plan ends without a bridge or finds no route, and gives the transferee back. P6b's handling of each result is unchanged, and so are
  its first two caveats (a block route's `hangup` sends no result: `timeout` at 9 s with the call up; a target that rings past 9 s).
- **A park under confirm-blind-transfer.** `valet_park` never bridges the parked call, so FreeSWITCH reports nothing until it is picked up
  (the pickup's bridge then sends 200 to the transferor, if it is still there), and keeps the transferor parked meanwhile, where its
  default hung it up at once. The gateway now hangs up the transferor itself as soon as the park's REFER is accepted, unless FreeSWITCH
  has (`endTransferor`, shared with a transfer's 200): the device hears `bye {transferred}` at once and the slot in the ack after it, as
  before. The transferee is in the dial plan by then: sofia.c transfers it before the REFER's handler returns, and
  `switch_ivr_session_transfer` clears both legs' signal bond, so `valet_park`'s auto mode parks the transferee, not the transferor (L2
  checks it, below).
- **fakefs acts as the profile now does:** blind transfers default to confirm-blind-transfer (`SetConfirmBlindTransfer(false)` gives
  FreeSWITCH's default; `transfer_test.go`'s proof-13 test names it); a park keeps the transferor and reports 200 at its pickup;
  `SetAgentDelay` (a slow vox-agent) and `SetAgentDown` (503). The testbed relies on the default.
- **Stale presence (P11's finding 3; feature `presence_stale`).** A v1 addition behind a feature, as contract/calling/v1's versioning rules
  want: the gateway announces `presence_stale` beside `presence`; a device that knows it watches with `presence_watch {stale: true}`; only
  such a watch is ever sent the field.
  - *The gateway:* once a failed poll finds a domain's last good poll older than presence's `Stale` (30 s, the age past which a new watch
    is refused), each such watch gets `presence {changes: [], stale: true}`, once, and the domain is logged (`presence_stale`, Warn, with
    the watchers and the age). The next good poll sends the changes since with `stale: false` (an empty list when nothing moved). A watch
    that went stale and current again before its sender woke gets only the changes. No status schema change: the per-domain fact is in the
    log lines.
  - *The contract, in three languages:* the schema (an optional boolean `stale` on both bodies), samples `presence_watch.2`, `presence.3`
    and `presence.4`, invalid cases for a `stale` that is not a boolean and a watch with another field; Python's contract test, Go's
    `protocol.PresenceWatch.Stale` and `Presence.Stale` (`*bool`, so a frame encodes back to itself) and strict decoder, TypeScript's guard
    and `FEATURES`.
  - *The client:* `PresenceWatcher` asks when the gateway announces the feature, and gains the status `stale` (the states are the last
    known; changes still apply; `stale: false` makes it `live`).
  - *The web:* People and the transfer picker show stale states as last known: a note ("PhotonVox can't check who's available right now,
    so these are the last known states. You can still call and transfer."), plain badges (a dashed border, no status color), ", last
    known" for screen readers. Parked calls are not offered meanwhile: a slot that emptied would park whoever dials it. Screenshot row
    `calls-people-stale` (§13.6), shot at the three sizes and looked at with `calls-people` and `calls-people-transfer`.
- **`park_test.go` gofmt'd** (one goroutine on one line, which gofmt splits).
- **For the lead on CT 610 (§12.8 item 19):** first install the vox-gateway built from P6c, then re-apply the apps profile with the new
  render; never the profile first (review, 2026-12-12). Under confirm-blind-transfer FreeSWITCH keeps a park's transferor parked
  (`park_timeout` 600 s) and reports nothing until the pickup, and only P6c's gateway hangs that leg up (`endTransferor`): with the P6b
  gateway CT 610 runs now, every app park would leave the device's call up and silent, with no `bye {transferred}`, and proof 6 would
  fail (a copy of P6c without `endTransferor` in `park`, against P6c's fakefs: `TestParkTheByeComesAtOnceThenTheSlot` gets no bye in
  10 s). The P6c gateway works with either profile (under FreeSWITCH's default its BYE and the gateway's may cross: harmless). So:
  `gateway/scripts/build.sh`, then `gateway/install.sh root@10.10.0.60 ~/.ssh/vox_staging --when-idle` (an update keeps the engine's
  settings and credentials), and check that the admin status's `version` is the P6c commit. Then `scripts/staging-check.sh`, then
  `engine/staging/apps-profile.sh check` (the diff adds `confirm-blind-transfer = true`, and says the rows in the database are DIFFERENT
  from the render, so `apply` alone would stop), then `apps-profile.sh undo` and `apps-profile.sh apply`, then `verify` (it now checks
  the setting), then `staging-check.sh` again. `undo` and `apply` stop and start the `apps` profile only, with no FreeSWITCH restart: the
  gateway's link drops and comes back, its devices register again (paced), and an app call up at that moment ends; internal, the desk
  phones and the production demo are untouched. (`sofia profile apps rescan` would read the setting without dropping app calls, since
  mod_sofia's settings loop also runs for a started profile, but no script does it and `apply` would still see the rows as different.)
  Then rerun proofs 5, 6 and 13 (`engine/staging/prove-apps.sh m2 5 6 13`):
  - proof 13's transfer to the premium number is refused (`ok: false`: `not_allowed` 403, or `timeout` when the block route ends in
    `hangup` and sends no result);
  - proof 5's blind transfer is acked once 203 answers, and the gateway hangs up Ada's leg at once before the ack (FreeSWITCH no longer
    does);
  - proof 6's park: the gateway hangs up the transferor.
  Read on CT 610: the NOTIFYs of a blind transfer (sofia-sip's own 100 first?) and their order against the gateway's BYE; that a park's
  transferee reaches the lot after the gateway's BYE of the transferor (P6c assumes it from the source); and nothing left in
  `show channels` after each.
- **Review fixes (2026-12-12).**
  - *The urgent lane takes only what FreeSWITCH's emergency route takes* (`Kept`, above: "Why a lane"). `Engine.Urgent` answers a `call`
    by `Kept`, and a held call by its `emergency` (the `urgent` field, the broad match, is gone). A new test,
    `TestA911CallNeverWaitsBehindACallToAColleaguesExtension`, holds a 911 call to `promptly` (500 ms) behind a transfer of a call to 112,
    a park of one to 1911 and a hold of one to `*67112`, each 1.5 s slow; with the broad match each of the three fails alone (1.5 s).
  - *A blind transfer's transferor is hung up at once on its 2xx* (`transferred`): under confirm-blind-transfer FreeSWITCH sends no BYE
    after it (sofia.c parks the transferor; mod_sofia.c's `BLIND_TRANSFER_RESPONSE` only sends the NOTIFY), and the gateway waited
    `TransferHangup` (1 s) for one before every blind transfer's ack, holding the device's other requests too. An attended transfer still
    waits for FreeSWITCH's BYE (it hangs up the transferor once it has replaced the call). Under FreeSWITCH's default the two BYEs may
    cross (each side answers the other's; the device hears one bye), so the two tests that held the gateway sent none there now hold only
    the bye; `TestTransferDoneEndsTheTransferorsCall` holds the ack inside half of a 2 s `TransferHangup` (it waited the whole of it
    before) and an attended transfer's BYEs as FreeSWITCH's.
  - *Tests the review found missing:* `TestAResumedEmergencyCallsRequestsNeverWait` (a 911 call a newer session resumed: its reoffer and
    bye go at once behind that session's transfer; it fails with `Urgent`'s held-call path answering false, the reoffer after 2.5 s), and
    `TestDialCountsTheCallsAgainBeforeItRecordsOne` (a test hook, `Engine.WhileDialing`, lands a call between `dial`'s first count and
    its record: a 911 call over the urgent lane while a third ordinary call dials, refused `too_many`; and a 16th call while a 911 call
    dials with 15 held, refused). It fails with the re-count removed, and with only its bound of 16 removed.
  - *Smaller:* Go's contract test compares `FeaturePresenceStale` with the schema's feature list too; `presence_test.go`'s `dev.next()`
    gives the oldest message not yet read (it gave the newest, so `TestStaleAndCurrentAgainBeforeTheSenderWokeIsOnlyTheChanges` failed
    every time with one CPU), and its log lines carry no wall clock (P11's `TestWatchGetsTheSnapshotThenEachChange` found "203" in a
    timestamp once); the doc comments of `Engine.Handle` and `Engine.transfer` say the two lanes; `PresenceBadge` has one doc comment.
- **Done-when results (2026-12-12):** `make test-gateway` passed twice in a row (vet clean, every package under `-race`, the gate's
  self-test and every target at 100%: `internal/presence/presence.go` 284 statements, `derive.go` 23, `session/revoke.go` 35).
  `-race -count=8` of the new and touched call tests (the 911 lane, the ordinary order, the stale scenario, every park and transfer test,
  scenarios 6 and 7) passed in 345 s, and `-race -count=20` of the session's lane tests and presence's stale tests passed. The three 911
  tests fail with `Engine.Urgent` answering false (the call's ack after 4.0 s behind a transfer, 2.0 s behind a park, 1.5 s behind a
  slow agent). `make test-calling`: both type checks, check-typed (46 files), 1,083 tests with the testbed's e2e, statements 100%,
  branches 99.53%, functions 100%, lines 100%, `presence/watch.ts` at 100%. `make test-web`: tsc clean, 553 tests; coverage statements
  98.90%, branches 93.12%, functions 98.41%, lines 99.45% (P11's were 98.82%, 92.58%, 98.30%, 99.43%; no threshold touched); the
  vendored shell check passes. The contract in three languages: Python's calling and gateway contract tests (319 passed), Go's
  (`internal/protocol`, in `make test-gateway`), TypeScript's (`test/contract.test.ts`, in `make test-calling`). Engine tests: 138
  passed; vox-agent: 129 passed. `govulncheck ./...` (v1.10.0, Go 1.27.5): no vulnerabilities. `gateway/scripts/build.sh` gave the
  same SHA-256 twice. Not run: anything on a host (no API change for `remote-test.sh`; the web image's headers and CSP are unchanged
  for `smoke-stack.sh`), and nothing on CT 610: the steps above are the lead's.
  *After the review fixes (2026-12-12):* `make test-gateway` passed twice in a row (vet clean, every package under `-race`, the gate's
  self-test 10 cases, `presence.go` 100% of 284, `derive.go` of 23, `session/revoke.go` of 35; `dial`'s re-count refusal now runs, 2
  times in `cover.out`). `-race -count=8` of the 911 lane tests (the three new ones included), the ordinary order, every transfer, park
  and domain test passed (372 s); scenarios 6 and 7 `-race -count=8`; the five changed transfer tests `-race -count=10 -cpu 1,2,4` (150
  runs); the session's lane tests `-race -count=20`; `internal/presence` `-race -count=10 -cpu 1,2,4`. Each new test fails on the code it
  pins (above). `make test-calling`: check-typed 46 files, 1,083 tests, statements 100%, branches 99.53%, functions 100%, lines 100%;
  the testbed's e2e 4 of 4, its transfer now 96 ms (1,087 ms before, the 1 s wait). `make test-web`: 553 tests; coverage 98.90%,
  93.12%, 98.41%, 99.45%, unchanged; the vendored check passes. Python's contract tests: 319 passed; engine: 138; vox-agent: 129.
  `govulncheck ./...` (v1.10.0, Go 1.27.5): no vulnerabilities. `gofmt -l` clean. `gateway/scripts/build.sh` gave the same SHA-256
  twice. Nothing ran on a host or on CT 610.

### P7: `@photonvox/calling` (spec §11)

**Done when:**
- `make test-calling` passes;
- the per-file thresholds hold at **100% lines and branches** for `src/core/emergency/**`, `src/core/call/machine.ts`, `src/core/protocol/guard.ts` and `src/core/device/sign.ts`, with a global threshold of 95 (a ratchet);
- the generated `route()` test, the full state × event table test and the contract test are green;
- `test/e2e.gateway.test.ts` passes against `vox-gateway-testbed` when that binary is built. It is skipped, with a message, otherwise; test-all builds it first.

*(Built 2026-12-11, branch `a1/p7`; review fixes 2026-12-12.)* §11.6 lists what the build changed from §11, including the e2e test's place
(`test/web/`), the interface `vox-gateway-testbed` must offer it (P6), what an emergency call survives, what the gateway must accept for it
(P5/P6), and the rule for extension 112 (resolved 2026-12-22: an OS-emergency number is an ordinary call only where it is a colleague's extension).

### P8: vox-agent changes (spec §12.4)

Two changes to `agent/vox_agent.py`:
- an optional second client secret, `VOX_AGENT_GATEWAY_SECRET`, limited to the operations in `VOX_AGENT_GATEWAY_OPERATIONS` (default and only allowed value: `live`);
- a `parked` list in `live`.

The docstring and `engine/live/vox-agent-live.env` notes are updated. The change is not installed on CT 600.

**Done when:** `cd agent && ~/.venvs/photonvox/bin/python -m pytest tests -q` passes. The tests cover, with FakeESL:
- the gateway secret refused for any other operation;
- a wrong secret refused;
- `parked` filtered by domain;
- the HttpAgent client talking to the agent.

As built, P8 also covers `agent/install.sh --gateway` and `--gateway-off`, and `agent/CHANGES` (§12.4 "As built").

### P9: engine scripts, installers, seed and harness (spec §12)

**Files:**
- `engine/apps-profile.sql.tmpl` and `engine/staging/apps-profile.sh` (check, apply, verify, undo).
- `engine/staging/webrtc.sh`.
- `engine/coturn/turnserver.conf.tmpl` and `engine/coturn/install.sh`.
- `gateway/install.sh` and `gateway/vox-gateway.service`.
- `engine/staging/a1-firewall.sh`.
- Additions to `scripts/staging-check.sh`.
- `api/scripts/dev_a1_seed.py` and `scripts/dev-stack.sh seed-a1`.
- The headless harness `engine/staging/a1/` and `engine/staging/prove-apps.sh`.

**Tests:** `engine/tests/test_a1_scripts.py` (pytest; fake ssh, scp and systemctl in `tmp_path`, as `agent/tests`' `_installer` does).

**Done when:**
- `~/.venvs/photonvox/bin/python -m pytest engine/tests -q` passes;
- `bash -n` passes on every script;
- the rendered SQL for staging and for production binds only 127.0.0.1, has no `wss-binding`, no `apply-inbound-acl`, `apply-register-acl` or `apply-proxy-acl`, and literal codec lists;
- the rendered coturn config denies every peer but the media address;
- the installer never writes a secret to stdout.

**P9a built (2026-12-12, branch `a1/p9a`): the engine side.** `engine/apps-profile.sql.tmpl` with `engine/apps_profile.py` (the read
query, the render, the review diff and the checks) and `engine/staging/apps-profile.sh`; `engine/staging/webrtc.sh`;
`engine/coturn/turnserver.conf.tmpl` and `engine/coturn/install.sh`; `engine/staging/a1-firewall.sh`; the event guard's loopback allow; the
A1 checks in `scripts/staging-check.sh`; `engine/tests/test_a1_scripts.py`, a step of `scripts/test-all.sh`. They are installed nowhere:
the lead runs them in L1 (§14). Where the build differs from §12, the subsection says so under "As built (P9a)". P9b (`gateway/install.sh`,
the unit, the seed and the harness) follows P5–P7.
- **The tests run the scripts against a fake engine.** Their ssh runs each command on the runner, with the engine's `/etc`, `/var/cache`,
  `/root` and `/usr/sbin/policy-rc.d` moved under the test's folder. `engine/tests/fake_engine.py` plays FreeSWITCH, `ss`, `systemctl`,
  `iptables`, fail2ban, nft and apt. The SQL runs on a **real** PostgreSQL 15 that the tests start (socket only), holding FusionPBX 5.5.12's
  columns and staging's internal profile as SPIKES §2e read it; the SQL tests skip on a machine without PostgreSQL's server. The fake
  `fs_cli` builds the `apps` profile from those rows, and refuses to start it while FusionPBX's stale sofia cache is there, as FreeSWITCH would.
- **The output formats the scripts parse come from mod_sofia's source** (`sofia status`, `sofia status profile`: the keys of bindings and
  addresses that are not set are left out (`WS-BIND-URL`, `WSS-BIND-URL`, `TLS-URL`, `TLS-BIND-URL`, `Ext-RTP-IP`, `Ext-SIP-IP`), and
  `Ext-RTP-IP` is spelled so). The fake engine prints them that way, and `verify` passes whether an unset key is absent or empty. L1
  still confirms the format on CT 610.
- **Review fixes (2026-12-12, same branch):**
  - `restore-spike` deletes only what FusionPBX's own extension delete removes, and backs all of it up (§12.2).
  - The event guard's list must be default deny (§12.1), and `alias` and `bind-params` are never cloned (§12.1).
  - `apply` starts or restarts nothing unless the rows are the render's in full, the profile row and the guard's list included (§12.1).
  - A firewall line keeps coturn's relay to FreeSWITCH's RTP range, and the installer refuses to run without it (§12.3, §12.6).
  - `a1-firewall.sh` finds its lines by their comment (§12.6).
  - `staging-check.sh` lists what it checks, and checks coturn's auth, its TCP relay and the relay line (§12.6).

**P9b built (2026-12-12, branch `a1/p9b`): the gateway's install, the seed, the harness and prove-apps.** `gateway/install.sh` and
`gateway/vox-gateway.service` with the staging settings in `engine/staging/vox-gateway.env`; `api/scripts/dev_a1_seed.py` and
`scripts/dev-stack.sh seed-a1`; the harness `engine/staging/a1/` (`device.mjs` and its page `page/device.ts`); `engine/staging/prove-apps.sh`;
the answer delay in `sipp/scenarios/phone-answer.xml`. Installed nowhere: the lead runs them in L1 and L2. §12.5 and §12.7 say under "As
built (P9b)" where the build differs from them; two findings are open for the lead there (a park's slot never reaches the device, P6/P7,
fixed on branch `a1/park` on 2026-12-12; the testbed lists no browser origin, P6).
- **Tests.** `engine/tests/test_a1_gateway.py` runs the installer against the fake engine, which gains scp, a counting sleep and the
  gateway's systemd: a restart runs the **real** gateway binary (built there with the pinned Go) and its `-check` over what was installed.
  `test_a1_harness.py` runs the harness in real headless Chromium (the guard, a measured call inside the page) and, when
  `gateway/cmd/vox-gateway-testbed` exists, against the testbed (skipped with a message otherwise). `test_a1_sipp.py` runs
  `phone-answer.xml` with SIPp on 127.0.0.1 where it is installed. `test_a1_seed_stack.py` runs `seed-a1` against a fake ssh.
  `api/tests/unit/test_dev_a1_seed.py` and `api/tests/api/test_dev_a1_seed.py` hold the seed (the latter on LXC 800).
- **Done when, as run (2026-12-12):**
  - `~/.venvs/photonvox/bin/python -m pytest engine/tests -q`: 114 passed, 1 skipped (the run against the testbed, which says why:
    `gateway/cmd/vox-gateway-testbed` is P6's, not on this branch).
  - The same with `VOX_GATEWAY_TESTBED` naming a testbed built from branch `a1/p6` (5ab8a8e, extracted with `git archive` into a scratch
    folder, never its worktree): the harness's run against it passes (pair, the key non-extractable in IndexedDB, connect, call, hold,
    resume, digits, park, pickup, blind transfer, a second session after stop, the gateway's 4401 for a replayed connect, another key's and
    a wrong host's, 911 refused, forget).
  - `bash -n` on every script: `test_every_script_parses` covers `engine/**/*.sh`, `gateway/*.sh`, `gateway/scripts/*.sh`,
    `scripts/staging-check.sh` and `scripts/dev-stack.sh`.
  - The installer never writes a secret to stdout or a command line: `test_no_secret_is_printed_or_put_on_a_command_line` (the gateway's,
    the agent's and coturn's secrets and the TLS key, across an install, an update and a rollback).
  - The seed refuses the demo organization and simulated instances (and production, a demo-marked organization, a phone system taken over
    in place, a domain held elsewhere, a gateway that does not prove itself) before writing anything: both seed test files.
  - `make test-unit`: 1,341 passed, 3 skipped. `COVERAGE=1 scripts/remote-test.sh` (`VOX_TEST_DIR=/root/vox-test/p9b`,
    `VOX_TEST_PROJECT=photonvox-test-p9b`): 1,735 passed, 8 skipped (the staging-only tests and the existing skips), and
    `check_critical` at 100% for every CRITICAL module. A first run failed 6 tests of P9b's own: two unit tests read `scripts/dev-stack.sh`
    and `engine/staging/vox-gateway.env`, which `remote-test.sh` does not ship; they moved to `engine/tests/test_a1_seed_stack.py`.
- **Review fixes (2026-12-12, same branch; each with a test that fails on the code before it):**
  - `gateway/install.sh` runs `systemctl reset-failed` before every restart: the unit's start limit counts manual starts, so after a build
    that kept failing to start, the rollback's restart was refused after the swap, and a second `--rollback` put the failing build back. A
    failure names the current and previous binaries. The same build installed again keeps `vox-gateway.prev` (§12.5 as built).
  - `lib.sh`'s answering phones give no `-set` again (an image built before P9b refuses it, and every older proof would have run with no
    phones); `fresh()` and prove-apps.sh's phones check that each SIPp still runs. prove-apps.sh needs `scripts/sipp.sh build` first (L1
    step 8, DEV.md).
  - The guard refuses `*67411`-like strings and non-ASCII input in both copies, `dtmf` refuses 911, 933 and 988, and the page asks
    `route()` before `dial()`. `no-ring` passes only for a device ready throughout. L2 #6's "slot reported" is its own check (red while the
    open item stands; the harness test is an explicit xfail; both fixed on `a1/park`, §12.7). L2 #7 measures from the API call, adds the self route (`device.mjs enroll`)
    and times the unregister and the BYE. L2 #10 checks the gateway's 480 in its log. A failed staging-check at the end fails the run.
    L2 #16 says what `.prev` now is (§12.7 as built).
  - The seed refuses a number another organization holds. DEV.md's table rows are separate again; §10.2 and P5's renewal notes point to
    §12.5; `analyze`, `canceled`.
- **Done when, rerun after the review fixes (2026-12-12):**
  - `~/.venvs/photonvox/bin/python -m pytest engine/tests -q`: 121 passed, 1 skipped (the testbed run; this branch has no
    `gateway/cmd/vox-gateway-testbed`). With `VOX_GATEWAY_TESTBED` naming a testbed built from main (55c298d, P6 merged; `git archive`
    into a scratch folder): 121 passed, 1 xfailed, the run against it passing everything up to the park slot (the open item above, still so
    after P6's merge), including `no-ring` on a device that stays connected and its failure once the gateway is gone.
  - `bash -n` on every script (`test_every_script_parses`, and by hand over 22: `engine/**/*.sh`, `gateway/*.sh`,
    `gateway/scripts/*.sh`, `staging-check.sh`, `dev-stack.sh`, `sipp.sh`): clean.
  - The installer never writes a secret to stdout or a command line (`test_no_secret_is_printed_or_put_on_a_command_line`); the
    rendered SQL and coturn checks (P9a's) pass in the same run.
  - `make test-unit`: 1,341 passed, 3 skipped. `COVERAGE=1 scripts/remote-test.sh` (`VOX_TEST_DIR=/root/vox-test/p9b`,
    `VOX_TEST_PROJECT=photonvox-test-p9b`): 1,737 passed, 8 skipped, `check_critical` at 100% for every CRITICAL module.
  - Not run (no host is reached by an agent): prove-apps.sh itself, the installer on a real systemd (the container has none as PID 1; the
    start limit is systemd.unit(5)'s, played by the fake), and the formats proof 7 and 10 read on CT 610 and LXC 800 (`sofia status
    profile apps reg`, `journalctl -u vox-gateway`, Python's `ready` through `docker compose exec -T`). L2 confirms them.

### L1, L2, L3: staging (spec §14)

### P10: the browser softphone (spec §13)

**Done when:**
- `npx tsc --noEmit -p tsconfig.app.json` passes, and `npx vitest run --coverage` passes with **no threshold lowered and no exclude widened** (statements had 0.02 points of headroom on 2026-11-27).
- The screenshot rows of §13.6 exist at the three sizes, with no HORIZONTAL SCROLL, and have been looked at.
- `scripts/smoke-stack.sh` shows the built web image sending `microphone=(self)` and the gateway origin in `connect-src`, and the production bundle contains no fake-engine code (a grep in the smoke step).

*(Built 2026-12-12, branch `a1/p10`.)* §13.7 lists what the build settled or changed, the shapes of P2's routes it was written against (P2 was
not merged), and what is left open. The done-when results: tsc clean; vitest 375 tests, statements 98.73% (was 98.04%), branches 91.41%
(was 90.74%), functions 98.27%, lines 99.44%, no threshold or exclude touched; every §13.6 row (and `calls-banner`) shot at the three sizes
with no horizontal scroll, and looked at; `smoke-stack.sh` (project `photonvox-test-p10`, at the final head) passed with `microphone=(self)`, the gateway in
`connect-src`, the calling code in the bundle and no file holding the fake's mark; the vendored shell check passes. **After the review
fixes** (same day, §13.7 "A call is never left without its controls" and the paragraphs it sits among): tsc clean; vitest 397 tests,
statements 98.72%, branches 91.48%, functions 98.31%, lines 99.46%, no threshold or exclude touched; the twelve softphone rows shot again
at the three sizes with no horizontal scroll (eighteen of the 36 images looked at, every row at least once); `smoke-stack.sh` (project
`photonvox-test-p10`, at the fixes' head) passed with the same four softphone checks; the vendored shell check passes. **Reconciled with
P2** (same day: main, with P2 and P3, merged into `a1/p10`; the web made to match P2's routes as built, §13.7 "P2's routes as the web calls
them"; no API change): tsc clean; vitest 448 tests, statements 98.75%, branches 91.68%, functions 98.33%, lines 99.47%, no threshold or
exclude touched; `make test-calling` 1008 passed and 1 skipped (the testbed's e2e, not built on this branch); the API unit tests 1335
passed, 3 skipped; `COVERAGE=1 scripts/remote-test.sh` (project `photonvox-test-p10r`) 1719 passed, 8 skipped, 99% in all, the critical
modules at 100%. The screenshot rows were not shot again: what the fixtures changed shows nowhere on them.

### P11: presence (spec §10.1 `internal/presence`, §11.5, §13.3)

**Done when:** gateway, agent and calling tests pass with race and coverage gates, the web ratchet holds, and screenshots exist for the People list.

*(Built 2026-12-12, branch `a1/p11`, on `a1/p6b`; review fixes the same day.)* Where the build settled or departs from §10.1, §11.5 and
§13.3, and what L3 must check:

- **The gateway (`internal/presence`).** Colleagues' states and parked calls come from vox-agent's `live` on the engine (D19), with the
  gateway's own agent secret, which reaches `live` alone (vox-agent 0.2.0 on; 0.5.0 adds `presence_in_domain`, below).
  - **States from one `live`** (`derive.go`): a registration on any profile makes its extension `available`; a leg whose presence_id
    names an extension (the contract's `^[1-8][0-9]{1,4}$`) makes it `ringing` or `on_call`, whatever is registered. FreeSWITCH names a
    leg's direction from its own side: an inbound leg is a call the phone placed (`on_call` from its first moment, ringing out or
    talking); an outbound leg rings the phone until it is ACTIVE, HELD or UNHELD (`on_call`). HANGUP legs say nothing. On a call outranks
    ringing, so call waiting reads as on a call. Trunk legs (`gateway: true`) are left out, and so is a leg whose presence_id's host is not
    the domain (vox-agent 0.5.0's `presence_in_domain` false): with manage-presence on, FreeSWITCH gives an inbound leg that has no
    presence_id `<From user>@<From host>`, so a carrier's leg on a profile of its own (CT 600's `htc`, `gateway: false`) with a short caller
    ID would name the extension of that number. An older agent does not say, and its legs count as before. An extension in neither list
    is `offline`; one the gateway never named is offline too (the client reads it so).
  - **`since`:** when the gateway saw the state begin (the poll that saw it); an extension first seen ringing or on a call takes its legs'
    earliest start (never one ahead of the gateway's clock). Parked calls: one per slot (two lot keys for one slot are one call to pick
    up, the earlier kept), in slot order, at most 100, `since` from the agent or the gateway's first sight of the slot (§12.4 "What the
    gateway must convert").
  - **Polling:** a domain is polled only while a device watches it, and 15 s after the last one leaves (a person who leaves Calls and
    comes back finds it warm): one poller per domain however many watch, 2 s between the end of one poll and the next, at most 4 polls
    at once on the engine (vox-agent serves 16 requests at once; vox-api's monitor keeps its share). `agentclient` now reads `live`'s
    registrations and channels, each field cut to 64 characters, and its answer cap rose from 256 KiB to 1 MiB (a 2,000-extension
    domain's `live` is well over 256 KiB).
  - **presence_watch** is acked with the snapshot once a poll newer than 30 s has succeeded. The device's session worker handles its
    requests one at a time, so a watch never waits on a domain that has been polled: one whose last poll failed, or whose last good poll is
    stale, is refused `engine_unavailable` with `retry_after_ms` 2000 at once, and the domain keeps being polled for the retry (a device
    that asks every 2 s keeps it warm, so an outage costs its worker nothing). Only a cold domain (no poll finished since its poller
    started) is waited for, up to 500 ms, and its first poll ends that wait whether it succeeded or failed: the worker waits only when that
    poll takes long (an agent that hangs: at most 500 ms, and only until the first poll fails at agentclient's 3 s). A second watch on one
    session replaces the first. A signed-out session kept for an emergency call (D15) is refused `not_allowed`, checked under the hub's
    lock, which a sign-out's `Drop` also takes, so a watch that a sign-out overtakes is ended by that `Drop`.
  - **Fan-out:** each poll's changes go to every watcher of the domain as `presence` messages from one goroutine per watcher; a device slow
    to take them gets each extension's newest state merged, never an unbounded queue. The snapshot holds at most 500 states and a message
    at most 500 changes (inside the 64 KiB frame); a larger domain's other states follow the ack. A domain holds at most 2,000 extensions:
    those it holds already, then the lowest-numbered of a poll (taken in extension order, never Go's map order); the rest are left out,
    logged once (`presence_too_many`). A change may reach the device before its watch's ack (the ack goes out after `Engine.Handle`
    returns); the client applies such changes after the snapshot.
  - **A watch ends** with `presence_unwatch`, its session (closed, replaced, dropped), a detach, a sign-out (`Revoke`, even while D15
    keeps the session) and a send that fails. `presence_unwatch`, and a second watch that replaces the first, return only once the ended
    watch's sender has stopped (at most the message it is writing, which the session's 10 s write timeout bounds): every message of that
    watch goes out before the ack, so a device that waits for the unwatch's ack before it watches again never takes an older change for
    one that came before the new snapshot. `presence.Engine` wraps the call engine as the hub's `session.Engine`: it answers the two
    messages and drops a device's watch on `Detach` and `Revoke`. vox-gateway announces `presence` (`main.Features()`); the testbed too
    (polled every 250 ms), with `-colleague <ext>[=ringing|on_call]` desk phones and `extension` and `colleagues` in `VOX_TESTBED`.
  - **Failures** change no state the devices see: they keep the last states (P6c: a watch that asks is told when those are the last
    known, `presence_stale`; P6's notes, "P6c"). A domain's failing polls are logged at once (`presence_poll_failed`), then at most once
    a minute with the count, and the recovery (`presence_poll_ok`). The status's `presence` gives the watchers and `last_poll_ok`, the last good poll of any domain, all domains
    together: with several phone systems on one engine (CT 600), one domain's failing polls show only in its `presence_poll_failed` line,
    which names the domain. No log line names an extension.
  - **fakefs's vox-agent** reports what presence reads: the gateway's registrations (profile apps), a leg per call as FreeSWITCH names it
    (the gateway's own calls inbound, its calls to the gateway's contacts outbound, ringing until answered) and desk phones a test sets
    (`SetPhones`). Scenario 22 (§10.10) runs presence through the whole gateway. `derive.go` and `presence.go` are in the 100% gate;
    `engine.go` (the wrapper) is run by scenario 22 in `internal/calls`, which a per-package profile does not count.
- **vox-agent 0.5.0** (review fix; `agent/CHANGES`): each `live` channel gains `presence_in_domain`, whether its presence_id's host is the
  domain asked for (compared without case). The host itself is never sent (on a carrier's leg it is the carrier's address). Every other
  field is unchanged. `test_live_holds_what_vox_gateways_presence_reads` pins the keys presence reads, with the gateway's secret, and
  `test_a_carriers_leg_never_names_an_extension` the carrier's leg. If another agent change reaches main first with 0.5.0, this one takes
  the next number.
- **The client (`PresenceWatcher`, §11.5 as built).** `watch()` asks once a session is up and the gateway announces `presence`, and again on
  every new session; the snapshot, then each change (those that came before the ack applied after it, in order). A watch on a session
  that is still ending an earlier one (`presence_unwatch` not acked yet: the Calls page left and opened again, or a StrictMode mount)
  asks once that ack is in, so no change of the earlier watch is kept as the new one's; a watch whose ack never came (`timeout`) is let
  go the same way (`presence_unwatch`) before it is asked again. A refusal is asked again after its `retry_after_ms`, else after 2 s
  doubling to 60 s; `not_supported` (not announced) waits for a session that announces it.
  The states stay, as last known, while the session is down (`waiting`). `unwatch()` sends `presence_unwatch`. Held to 100%
  (`test/presence.test.ts`); the e2e against the testbed watches a colleague's desk phone, the line on a call and a parked call.
- **The web (§13.3's Presence row as built).** Calls shows a **People** list beside Recent calls: the company directory's people (your own
  lines left out) with each one's state as a word and an icon in a badge (Available, phone; Ringing, bell; On a call, phone in talk;
  Offline, phone, plain), only while the gateway says it (`live`); "Checking who's available…" before the first answer, and "Who's
  available can't be shown right now. You can still call and transfer." while it cannot say or the connection is down. A row's button is
  Call, or, while a call here may be transferred, Transfer, which opens the transfer picker with that person picked; the picker shows the
  states too. **Parked calls** (only while there are some) list each slot, how long ago, and Pick up. A search field shows above 12
  people. The Hub watches per organization while a page asks (`watchPresence`, counting pages; the last to let go unwatches), so the
  gateway polls only while Calls is open. Icons are the vendored set's (`phone`, `events`, `calls`). The fake gateway answers
  `presence_watch` and sends changes (`presenceChange`); screenshot rows `calls-people` and `calls-people-transfer` (§13.6), and every
  enrolled row now has colleagues' states.
- **Departures:** §11.5's callback is on a `PresenceWatcher` beside the engine, not on `CallingEngine`. The People list is on Calls only,
  watched while that page is open (not for the whole session). §13.3 "click to call or transfer" is a button per row, not the row itself.
  D19 said `live` gains only `parked`; P11's review added `presence_in_domain` (vox-agent 0.5.0).
- **Open (for the lead and P12):**
  - *Not known now: resolved in P6c (`presence_stale`; P6's notes, "P6c").* While vox-agent's `live` kept failing, the gateway sent its
    watchers nothing, so the client stayed `live` and the People list (`Calls.tsx`) showed the last states, badges and all, as if
    current, for as long as the outage lasted (§15's restart table says a vox-agent restart drops presence "for a few seconds"; a longer
    outage was not shown). Of the two options (a v1 addition behind a feature, `presence {stale: true}` once a domain's last good poll is
    older than 30 s and cleared when polls recover; or the gap accepted as a known limitation), P6c built the first. The gateway's status
    still says `last_poll_ok` for the engine as a whole (all domains together); the `presence_poll_failed` and `presence_stale` log lines
    name the domain. A per-domain status field would change `contract/gateway/v1`'s status schema: the lead's or P12's call.
  - *Presence is per phone system, the directory per site.* Every device in a domain is sent every extension's state (extension and
    state only), while `GET /me/directory` lists only the sites the person's grant reaches; the web shows only directory people. For P12's
    review: whether a site-limited person may see other sites' states.
  - *The agent's log:* vox-agent logs one line per request, so one every 2 s for each watched domain (`client=gateway`).
- **For L3 (CT 610; the rules above assume FreeSWITCH's channel facts):** (1) desk-phone and app legs carry the extension's presence_id
  (FusionPBX's directory and dial string set it), on calls placed and calls received; (2) an inbound DID call's trunk leg is not taken for
  the called extension (a trunk on its own profile, CT 600's `htc`, is `gateway: false`, so its presence_id must not name the extension),
  or the callee reads on a call while it rings; (3) the callstates a ringing desk phone and app show (RINGING, EARLY; DOWN before the 180);
  (4) a change within 3 s (2 s polls plus `live`'s time); (5) `live`'s time per poll with a busy lot; (6) what a parked call's own leg
  reads: when its presence_id names an extension (a colleague parked by another), that colleague reads on a call while the call waits in
  the lot, which is right only if FreeSWITCH keeps the leg's presence_id through the park; (7) with vox-agent 0.5.0 installed, desk-phone,
  app and dial-string legs report `presence_in_domain: true` (their presence_id's host is the domain: FusionPBX's directory and dial
  string, and the gateway's From), and an outside call on the trunk's profile `false`, so (1) holds; until 0.5.0 is installed the gateway
  counts every leg as before; (8) `live`'s time on a cold domain against the 500 ms first wait: a first watch after 15 s with nobody
  watching waits for the first poll, and one slower than that is refused (the page says "can't be shown" for about 2 s, then the retry
  is answered).
- **Done-when results (2026-12-12, at the build's head, before the review fixes):** `make test-gateway`: vet clean, every package passes
  under `-race`, the gate's self-test and every target at 100% (`internal/presence/derive.go` 23 statements, `presence.go` 244; the package
  95.7% with the wrapper, which scenario 22 runs). vox-agent: `pytest agent/tests` 128 passed, `vox_agent.py` at 100% of 539 statements.
  `make test-calling`: both type checks, check-typed (46 files), 1,070 tests (the testbed's e2e among them, not skipped), statements 100%,
  branches 99.52%, functions 100%, lines 100%, `presence/watch.ts` held to 100%. Web: tsc clean; vitest 506 tests, statements 98.82% (was
  98.78% on `a1/p6b`), branches 92.58% (92.30%), functions 98.30% (98.25%), lines 99.43% (99.41%), no threshold or exclude touched; the
  vendored shell check passes. Screenshots: every Calls row (`calls-*`, nine rows) and `my-phone`, `my-phone-not-linked` shot at the three
  sizes with no horizontal scroll; looked at: `calls-people` and `calls-people-transfer` at all three, `calls-ready`, `calls-active`,
  `calls-mic-blocked` (desktop), `calls-incoming` (phone), `calls-transfer` and `calls-setup` (tablet). Not run: `smoke-stack.sh` (the web
  image's headers and CSP are unchanged) and anything on a host.
- **Review fixes (2026-12-12, same branch; each with a test that fails on the code before it):**
  - A domain past 2,000 extensions dropped a different set each run (`apply` ranged over a map), so `TestLargeDomain` failed about one
    run in 25 and `make test-gateway` with it. New extensions are taken in extension order (`TestTooManyKeepsTheLowest`; `TestLargeDomain`
    passed 200 runs, and 50 under `-race`).
  - A watch on a failing domain held the device's session worker for the whole 1.5 s, every 2 s while the page retried: a 911 call sent
    behind it waited 1.46 s. A polled domain is now refused at once, and a cold domain's first poll ends the wait whether it succeeds or
    fails (500 ms at most). `TestScenario22ARefusedWatchHoldsNothing` (vox-agent unreachable, three rounds, the 911 call's ack within
    300 ms; it took 1.46 s before) and `TestWatchBeforeAndWithoutAGoodPoll`.
  - A watch again on the same session (unwatch, then watch: leaving Calls and coming back) could deliver the old watch's change, written
    as the unwatch came, after the new snapshot, and the device kept the older state. `presence_unwatch` and a replacing watch now return
    once the old sender has stopped, and `PresenceWatcher` asks again only after the unwatch's ack (and lets a timed-out watch go first).
    `TestUnwatchWaitsForTheMessageUnderWay`, `TestWatchAgainWaitsForTheOldWatchsMessage`, and four tests in `test/presence.test.ts`.
  - A sign-out between Watch's look at `Revoked()` and its lock left a watcher (and the domain's polling) on the signed-out session that
    D15 keeps open. The look is under the lock (`TestSignOutDuringAWatchLeavesNoWatcher`).
  - A carrier's leg with a short caller ID named the extension of that number (above): vox-agent 0.5.0's `presence_in_domain`, read by
    `agentclient` and `derive`; fakefs reports it and has outside calls on a carrier's profile (`SetCarrierCalls`), and scenario 22 rings
    one in with caller ID 204 while desk phone 204 stays available.
  - `last_poll_ok` is said to cover all domains together (the package comment, this section, `contract/gateway/v1`'s README); the stale
    People list stays open for the lead (above).
- **Done when, rerun after the review fixes (2026-12-12):** `make test-gateway`: vet clean, every package passes under `-race`, the gate's
  self-test (10 cases) and every target at 100% (`internal/presence/derive.go` 23 statements, `presence.go` 264; the package 96.0%).
  `go test -count=200 -run 'TestLargeDomain|TestTooManyKeepsTheLowest' ./internal/presence` and the same with `-race -count=50`: ok;
  `-race -count=20 ./internal/presence ./internal/agentclient` and `-race -count=10 -run TestScenario22 ./internal/calls`: ok. vox-agent:
  `pytest agent/tests` 129 passed, `vox_agent.py` at 100% of 540 statements. `make test-calling`: both type checks, check-typed (46
  files), 1,074 tests (the testbed's e2e among them), statements 100%, branches 99.53%, functions 100%, lines 100%, `presence/watch.ts`
  held to 100%. Web (no web change): tsc clean; vitest 506 tests, statements 98.82%, branches 92.58%, functions 98.30%, lines 99.43%;
  the vendored shell check passes. Screenshots: `calls-people` and `calls-people-transfer` shot again at the three sizes (the real
  PresenceWatcher under the dev server); looked at desktop and phone. Not run: `smoke-stack.sh` and anything on a host.

### P12: security review, docs, reports (spec §15, §16)

- Run the §15 checklist, each line signed with its test or evidence, and a `/security-review` pass over the A1 diff.
- Write the docs:
  - ENGINE.md (the A1 parts on CT 610, and that CT 610 serves the production demo);
  - a new `docs/OPERATIONS.md` (the suite's 8 sections, with vox-gateway and coturn sections);
  - SPIKES §2e;
  - BUILD-LOG;
  - BUILD-GUIDE status;
  - DEPLOY.md "Proposed for GATE A1a", with the proposal files of §16.
- The GATE A1 report follows BUILD-GUIDE §11.

**Built (2026-12-12, branch `a1/p12`, on `a1/p6c`).** The report is the GATE A1 report (no longer in the repository): what was built, the tests, what was verified on
staging and what only in tests (with L1's and L2's numbers), what Connor is asked; its Appendix A signs §15.1 line by line, Appendix B the
threat model, Appendix C the security review of the whole A1 diff. Where the build differs from the list above:
- **Fixed by the review**, each with a test that fails on the code before it: the gateway's public port kept idle connections that never
  upgraded (no keep-alive there now, `TestThePublicPortKeepsNoIdleConnection`); a public name no device could sign for passed `-check`
  (a DNS name or an IP address with a port of 1-65535 now, `TestEachRefusal`); TURN behind CT 600's NAT (below). Accepted or open items are
  in the GATE A1 report's Appendix C (unauthenticated sockets before `connect`, presence across sites, staging's SIPp passwords on a
  command line, pairing timing, proxy variables).
- **Fixed by the review of P12** (2026-12-12; the GATE A1 report Appendix C, items 4-9), each with a test that fails on the code before it: the
  public port still had no cap on connections before their upgrade, each held up to `ReadHeaderTimeout` (now at most 20 per address and
  1,000 in all, more closed at accept: `limits.Listener`, `TestThePublicPortCapsConnectionsBeforeTheUpgrade`); `a1-firewall.sh apply`
  without the public address removed coturn's nat line while coturn relied on it (now refused while `/etc/turnserver.conf` names an
  `external-ip`); the nat line matched every UDP packet for the public address (now two lines, coturn's relay traffic only); `undo` left
  the `*nat` table it made in rules.v4 (now the file before A1 again); STUN and TURN URLs took any text, so the live settings half filled
  passed `-check`, and a public name could carry a port or a numeric host a browser reads otherwise (`TestEachRefusal`'s new rows); and
  DEPLOY.md's GATE A1a steps (the TURN sequence, HUEPC's test calls after each engine step, A7's agent upgrade to 0.5.0).
- **TURN behind NAT (a deviation from §16's "coturn with a real certificate").** CT 600 is behind the colo's NAT (FreeSWITCH's autonat) and
  staging is not: with the production candidate ACL `wan.auto`, coturn's relayed address 10.10.0.21 would be refused, and the peer a device
  asks for is FreeSWITCH's public address. `engine/coturn/install.sh` gained `--external-ip <public ip>` (`external-ip=<public>/<listen>`,
  the public address allowed as a peer), and refuses it unless two nat OUTPUT lines commented `photonvox-a1-turn-local` (live and in
  rules.v4) deliver on the host itself the UDP for the public address from coturn's relay ports (any destination port) and from
  FreeSWITCH's RTP range to the relay ports, so the relay drop line still sees every relayed packet over `lo` and nothing else the host
  sends to its public address is touched. Unproven on a real NAT: DEPLOY.md's step A9 proves it with relay-only calls before anyone but
  the proof's devices enrolls (the TURN servers are in the gateway's settings from A4; A9 says how to take them out if the proof fails).
- **The proposal files** (§16), in `engine/live/`, never run: `a1-check.sh` (read-only checks), `a1-firewall.sh` (the lines for CT 600:
  8782 from 10.2.1.5 on wg-mgmt, devices and TURN from anywhere, the relay drop line, the two nat lines; once coturn is set up behind NAT,
  `apply` refuses any address but coturn's), `apps-profile.sh` (staging's script run on the engine itself with the production render; never
  a FreeSWITCH restart), `vox-gateway-live.env` (refused by the gateway's own `-check` until every placeholder is filled: live-a's instance
  id, and the public name in the names and the STUN and TURN URLs), `vox-gateway-live.conf` (a drop-in: the gateway yields CPU and
  I/O to FreeSWITCH), `coturn-live.conf` (the installer's render behind NAT, for review). snmpd's bind and Opus are commands in DEPLOY.md.
  `engine/tests/test_a1_live.py` runs them against the fake engine made to look like CT 600 (the fake's iptables gained the nat table).
- **Docs:** a new [OPERATIONS.md](OPERATIONS.md) (the suite's eight sections, then vox-gateway and coturn); ENGINE.md's "A1 on staging"
  (what CT 610 holds, its ports, that it serves production's demo, what a restart drops) and a line under production (nothing of A1 on CT
  600); DEPLOY.md's "Proposed for GATE A1a" (A0-A9, in §16's order, each with its undo); BUILD-GUIDE's status. SPIKES §2e and BUILD-LOG were
  the lead's (L0, L1, L2) and are unchanged.
- **Done when, as run (2026-12-12):** see the GATE A1 report §2 for the numbers: `make test-gateway` (vet, `-race`, the 100% gate), `make
  test-calling` (with the testbed's e2e), `make test-web`, `pytest engine/tests`, `pytest agent/tests`, and `COVERAGE=1 scripts/remote-test.sh`
  on LXC 800 (`photonvox-test-p12`) all pass; `govulncheck` clean; `gateway/scripts/build.sh` gave the same SHA-256 twice. Run again after the
  fixes to the review of P12 (the GATE A1 report §2).

### P13: optional, non-gating

- **Self-service ring** (§9.5): the user changes where their own calls ring.
- **Own call history:** a new read-only vox-agent operation `calls {domain_name, extension, since, limit ≤ 50}` and `GET /tenants/{tid}/me/calls`, own lines only.

Either can slip to A3 without blocking GATE A1.

---

## 6. Contract: `contract/calling/v1`

### 6.1 Session

| Item | Rule |
|---|---|
| URL | `wss://<gateway host>[:port]/v1/device`; TLS always (D21) |
| Subprotocol | `photonvox.calling.v1`; an upgrade without it is refused (HTTP 400) |
| Envelope | `{"id": "<1-64 [A-Za-z0-9_-]>", "type": "<type>", "ts": "<RFC 3339 UTC, ms>", "body": {…}}`. `id` is idempotent per session. |
| Ack | `{"id", "type": "ack", "ts", "body": {"ack": "<id>", "ok": true, "result": {…}}}` or `{"ok": false, "error": {"code", "detail" (≤300 characters, one plain sentence), "sip_status"?, "retry_after_ms"?}}` |
| What is acked | Every message except `ack`, `hello`, `signed_out` and `going_away`, within 10 s |
| Keepalive | The gateway sends `ping` every 25 s, and the device acks it. The device treats 60 s without any message as a dead link. Browsers cannot see WebSocket ping frames. |
| Limits | 65,536 bytes per frame; `sdp` ≤ 16,384 characters starting with `v=0`; `to` matches `^\+?[0-9*#]{1,32}$`; `digits` match `^[0-9*#A-D]{1,32}$` |
| ICE | Non-trickle in v1: full offers and answers after bounded gathering (Guard's `gathered(pc, maxMs)`). Trickle is v2 material. |
| Call ids | UUIDs. The device makes them for its outgoing calls; the gateway makes them for incoming calls. They are scoped per device. |
| Versioning | New optional fields and message types stay in v1 behind a `features` flag the gateway announces in `hello`. A device sends a v1 addition only when it is announced. A changed or removed field is v2, and the gateway then serves v1 and v2 side by side for at least one app release cycle. |

### 6.2 Messages (G = gateway, D = device)

| Type | Dir | Body | Ack result / follow-up | Feature |
|---|---|---|---|---|
| `hello` | G→D | `{protocol: 1, nonce: b64url(32 bytes), server_time, expires_in_s: 30, features: [...]}` | first frame; not acked | core |
| `connect` | D→G | `{device_id, sig: b64url(64 bytes), platform: browser\|desktop\|ios\|android, app_version, resume: [call_id ≤ 16]}` | `{session, line: {user, extension, name, ring, state: ready\|unavailable, reason?}, features, limits: {calls: 3, message_bytes: 65536}, ice: {servers, ttl_s}, calls: [{call_id, state}] ≤ 16}` (P1, 2026-12-11: both lists hold 16, not 3, because emergency calls bypass the cap of 3, §10.7). On failure: no ack, close 4401 (or `signed_out` then 4410, §6.3) | core |
| `ping` | G→D | `{}` | `{}` | core |
| `ice` | D→G | `{}` | `{servers: [{urls[], username?, credential?}], ttl_s}` | core |
| `call` | D→G | `{call_id, to, sdp}` (offer) | `{}` = setup started; then `progress`, `answered` or `bye` | core |
| `progress` | G→D | `{call_id, state: trying\|ringing\|early, sdp?}` | `{}` | core |
| `answered` | G→D | `{call_id, sdp}` | `{}` | core |
| `ring` | G→D | `{call_id, from: {number, name?}, sdp, ice: {servers, ttl_s}}` | `{}` = ringing on the device | core |
| `answer` | D→G | `{call_id, sdp}` | `{}`, or error `call_gone` if a CANCEL won | core |
| `decline` | D→G | `{call_id, reason: busy\|decline}` | `{}`. Stops this device only (486 or 603 on its fork) | core |
| `cancel` | D→G | `{call_id}` (own outgoing call, unanswered) | `{}` | core |
| `cancel` | G→D | `{call_id, reason: answered_elsewhere\|caller_gone\|timeout}` | `{}` | core |
| `bye` | both | `{call_id, reason?: hung_up\|remote_hung_up\|failed\|transferred\|signed_out\|shutdown\|lost, sip_status?}` | `{}` | core |
| `reoffer` | both | `{call_id, sdp, purpose: hold\|resume\|ice_restart\|remote}` | `{sdp}` (the answer) | `hold` |
| `dtmf` | D→G | `{call_id, digits, duration_ms: 40-400}` | `{}`. **Fallback only**, sent as SIP INFO; the primary path is RFC 4733 in media (`RTCDTMFSender`), which PhotonEntry's `#` needs | `dtmf` |
| `transfer` | D→G | `{call_id, to}` (blind) or `{call_id, replaces: call_id}` (attended; both calls this device's) | `{}` once the REFER is accepted (P6b, 2026-12-12: once the transfer is done, its REFER's final NOTIFY a 2xx; an error otherwise, §10.6) | `transfer` |
| `transfer_progress` | G→D | `{call_id, status: trying\|ringing\|done\|failed, sip_status?}` | `{}` | `transfer` |
| `park` | D→G | `{call_id}` | `{slot: string\|null}` | `park` |
| `pickup` | D→G | `{call_id, slot: ^[0-9]{1,4}$, sdp}` (P1, 2026-12-11: 1–4 digits, because FusionPBX's slots are `*5901`–`*5999`, SPIKES §2e) | like `call` | `park` |
| `line` | G→D | `{user, extension, name, ring, state, reason?}` when the registry changes this device's line | `{}` | core |
| `presence_watch` | D→G | `{}` (own domain); `{stale: true}` asks to be told when the states go out of date (P6c, 2026-12-12; sent only when `presence_stale` is announced) | `{states: [...], parked: [...]}` | `presence` (`stale`: `presence_stale`) |
| `presence_unwatch` | D→G | `{}` | `{}` | `presence` |
| `presence` | G→D | `{changes: [{extension, state: available\|ringing\|on_call\|offline, since}], parked?: [{slot, since}], stale?: true\|false}` (`stale` only to a watch that asked: `true`, the states are the last known; `false`, current again with the changes since; P6c) | `{}` | `presence` (`stale`: `presence_stale`) |
| `signed_out` | G→D | `{reason: signed_out\|revoked\|removed}`, then close 4410 | not acked | core |
| `going_away` | G→D | `{retry_after_ms}` (2–5 s with jitter), then close 1012 | not acked | core |

**Error codes:**

| Code | Meaning |
|---|---|
| `bad_request` | The body is malformed |
| `unknown_call` | No such call on this device. Also the answer for another device's call, so call ids cannot be probed. |
| `call_gone` | The call ended before the request |
| `not_allowed` | The destination or transfer target was refused |
| `busy` | The line or the engine is busy |
| `too_many` | A rate or concurrency limit was reached |
| `line_unavailable` | No credential, the registration was refused, or the registry is stale |
| `engine_unavailable` | FreeSWITCH could not be reached |
| `timeout` | The operation timed out |
| `not_supported` | Not offered by this gateway |
| `draining` | The gateway is restarting |
| `internal` | An internal error |

**Close codes:**

| Code | Meaning |
|---|---|
| 1000 | Normal |
| 1012 | Restarting (after `going_away`) |
| 4400 | Bad message, or no subprotocol |
| 4401 | Not authorized. Uniform for every authentication failure. **Never proof of revocation**: the device does not wipe on it (photonboard `revocation.ts`). |
| 4408 | No `connect` within 10 s |
| 4409 | Replaced by a newer session of the same device |
| 4410 | Signed out. Sent only after a valid signature by a revoked key, so the device wipes on it. |
| 4413 | Message too large |
| 4429 | Too many connections, failed connects or messages |

### 6.3 Signing strings

All signing strings are newline-joined UTF-8. The signature is ECDSA P-256 over SHA-256, P1363 r‖s (64 bytes), in base64url without padding. `key_sha256` is the lowercase hex SHA-256 of the SPKI DER.

| Label | String |
|---|---|
| connect | `photonvox-connect.v1\n<device_id>\n<nonce>\n<host>`. `<host>` is the lowercase host of the URL the device stored at enrollment, with `:port` unless the port is 443. The gateway accepts only hosts in its `VOX_GATEWAY_PUBLIC_NAMES`. |
| enroll | `photonvox-enroll.v1\n<tenant_id>\n<user_key>\n<key_sha256>\n<unix t>`, accepted within ±300 s |
| pair | `photonvox-pair.v1\n<normalized code>\n<key_sha256>\n<unix t>`, accepted within ±300 s |

Replay of an enroll or pair proof is harmless: public keys are unique, and a code is single use. The device-request string for vox-api is defined in A3 (D14, built in lane G, [A3-PUSH.md](A3-PUSH.md)): `push` = `photonvox-push.v1\n<device_id>\n<kind>\n<token_sha256>\n<unix t>`, accepted within ±300 s and only for a `t` later than the last accepted for the device.

### 6.4 `contract/gateway/v1` (vox-api → vox-gateway admin API)

**Signature:** every request carries `X-PhotonVox-Signature: t=<unix>,n=<hex nonce>,v1=<hex HMAC-SHA256(secret, "<t>.<n>.<METHOD>.<path>." + body)>`, exactly as `app/engine/agent.sign()` and `agent/vox_agent.py verify()/Replay/plausible()`. That means ±300 s, a nonce replay set, and the header checked before the body is read.

**Routes:**

| Route | Body / answer |
|---|---|
| `PUT /v1/registry/{domain}` (≤ 16 MiB; P1, 2026-12-11: 2 MiB could not carry every snapshot the schema accepts, gateway README "Size") | `{"instance_id", "revision", "sealed": "<b64url(nonce12 ‖ ciphertext ‖ tag)>"}`. Answers 200 `{revision}`; 200 for an equal revision with an identical body; 409 `{current}` for a revision ≤ current; 403 for a foreign `instance_id`; 400 when the schema fails or the seal does not open. |
| `DELETE /v1/registry/{domain}` | `{"instance_id", "revision"}`. Drops the domain (its devices get `signed_out`). Used by `set-gateway off` and later moves. The revision must be newer than the current one, and the gateway keeps it after the drop, so an older PUT cannot bring the domain back (P1, 2026-12-11; gateway README). |
| `GET /v1/registry` | `{"domains": {"<domain>": revision}}` |
| `GET /v1/status` | §10.8 |
| `GET /v1/devices/seen` | `{"<device_id>": "<last connected, ISO>"}`: now for a device connected at the time, else when its last session ended (P5, 2026-12-12: so the 30-day idle sweep never signs out a connected browser) |
| `GET /healthz`, `GET /readyz` | Unsigned; no detail beyond up/ready and the version |

**Sealing:**
- key = HKDF-SHA256(ikm = the secret's UTF-8, salt = `photonvox-gateway`, info = `registry.v1`, 32 bytes);
- AES-256-GCM with a random 12-byte nonce;
- AAD = `photonvox-registry.v1\n<instance_id>\n<domain>\n<revision>`.

**Plaintext snapshot** (`registry.schema.json`):

```json
{
  "schema": "photonvox-registry.v1",
  "instance_id": "uuid", "phone_system_id": "uuid", "tenant_id": "uuid", "domain": "a1.vox.test",
  "revision": 1765483200123, "issued_at": "2026-12-15T14:03:11.402Z",
  "status": "active",
  "lines": [
    {"user": "u-ada", "extension": "201", "name": "Ada Park", "ring": "everywhere", "credential": "<24 characters>"}
  ],
  "devices": [
    {"id": "uuid", "user": "u-ada", "platform": "browser", "public_key": "<SPKI b64url>", "wake": "none", "state": "active"},
    {"id": "uuid", "user": "u-ada", "platform": "browser", "public_key": "<SPKI b64url>", "state": "signed_out", "until": "2027-01-14T00:00:00.000Z"}
  ]
}
```

Rules:
- `status` is `active` or `suspended`.
- `lines` are only the users with at least one active device (D5).
- `credential` is `null` when PhotonVox holds no `engine_secret` for the extension.
- Revoked devices stay 30 days as `signed_out` tombstones, so their holder can be told to wipe.
- `wake` is always `none` in A1. A3 adds `fcm`, with `push: {kind: "fcm", token}` on the device (contract/gateway/v1 README; [A3-PUSH.md](A3-PUSH.md)).

**Status:** `status.schema.json` describes the §10.8 answer.

---

## 7. Device identity and enrollment

### 7.1 Keys

The device makes its own P-256 key and never exports the private half. vox-api refuses anything carrying private material (PKCS#8, or a JWK with `d`), and any curve but P-256.

**In the browser (A1):**
- The key is made with `crypto.subtle.generateKey({name: "ECDSA", namedCurve: "P-256"}, false, ["sign"])`. Only the public key is exported, as SPKI.
- The `CryptoKeyPair` is stored by structured clone in IndexedDB: database `photonvox-calling`, store `devices`, key `<tenant_id>:<user_key>`, holding `{device_id, gateway_url, keys, created_at}`.
- Nothing else about calls is kept in the browser.

### 7.2 Linking a person to a phone user (D7)

**The link:** `phone_user_link(phone_system_id, user_key) → person_id`, one person per phone user. A person may have several lines.

**Who sets it:** an admin with `vox.phone.enroll` reaching the user's site. The person must hold a **direct** access row in the organization, and the user must be in the published document.

**Suggestions:** people of the organization whose email matches the user's email (case-insensitive), with "link all suggested" for a large office.

**A link ends** when:
- the admin unlinks it;
- the user leaves the published document;
- the person is removed or deactivated;
- the person's access to the organization is removed.

The line's devices are revoked in the same transaction.

### 7.3 Ways in

| Path | Request | Checks (`devices.py`, CRITICAL) | Result |
|---|---|---|---|
| **PhotonID** (the browser in A1) | `POST /tenants/{tid}/me/devices` with the person's bearer token and `{user_key, public_key, key_alg: "ES256", platform, model ≤80, app_version ≤40, label ≤80, proof: {t, sig}}` | The organization is active (else 403 `organization_suspended`). The link is to this person. The user is in the published version. The phone system is not adopted. `engine_secret extension:<ext>` exists. The instance has a gateway. The person's grant reaches the user's site. At most 10 active devices on the line. `key_sha256` is new. The proof is valid. | 201 `{device_id, gateway_url, line: {user, extension, name}}` |
| **QR pairing** (A1: harness and admin UI; A3: the app scans) | `POST /devices/v1/pair` with no bearer and `{code, public_key, key_alg, platform, model, app_version, label, proof: {t, sig}}` | Throttles first. The code is normalized and looked up by HMAC under every `SECRETS_KEY` (label `photonvox-pairing.v1`; Guard's `enroll.py`). `SELECT … FOR UPDATE`: not used, not canceled, not expired. Organization active. The same line checks. The proof is valid. | 201 `{device_id, tenant_id, gateway_url, line}`. **Every failure is the same 404**: "That code isn't valid. Ask your admin for a new one." |

**Codes** (photonguard `api/app/enroll.py`):
- 8 characters from `ABCDEFGHJKLMNPQRSTUVWXYZ23456789`, shown as `XXXX-XXXX`;
- valid 15 minutes, for one user, used once;
- a new code for the same user cancels the earlier one;
- at most 50 pending per organization;
- stored only as an HMAC with a 4-character hint.

**The payload** is `https://<web origin>/pair#<CODE>`. The fragment never reaches a server log. The app (A3) accepts only its own configured web origin, so a hostile QR cannot point it at another server. A1 shows the code and the payload as text.

### 7.4 Who may do what

| Action | Who | Route |
|---|---|---|
| See own lines, the company directory, own devices; enroll | The linked person (`vox.self.manage`, reaching the line's site) | `GET /tenants/{tid}/me/lines`, `GET …/me/directory`, `POST …/me/devices`, `GET /me/devices` |
| Sign out own device | The person. **Works while the organization is suspended** (the route is not tenant-scoped). | `DELETE /me/devices/{device_id}` |
| List and sign out any device in reach; link and unlink; make and cancel pairing codes | Admin or owner (`vox.phone.enroll`, narrowed by the user's site through `visible_sites`). Sign-out and cancel also work while suspended. | §8.3 |
| Automatic revocation | The system | §8.5 |

Partner admins act through their grant and are audited with `actor_source` = the grant's source. Photon staff need a grant, as on every `/tenants/*` route.

**Suspended organizations:** enrolled devices keep calling, consistent with tenant_ctx's "its phone system keeps running". New enrollment and new codes are refused. **Connor: confirm.**

### 7.5 Audit

Each action is written in the same transaction, in the house form.

| Action | Actor | target_type | Detail (never a key, code or secret) |
|---|---|---|---|
| `phone_user.linked` / `phone_user.unlinked` | admin (`**_who(ctx)`) | `phone_user` | user_key, person_id |
| `device.enrolled` | the person | `app_device` | user_key, platform, label, key hint (first 8 of `key_sha256`) |
| `device.paired` | `actor_id=None`, `actor_source="device"`, label `paired device` | `app_device` | user_key, platform, pairing code id |
| `pairing_code.made` / `pairing_code.canceled` | admin | `pairing_code` | user_key, expires_at, hint |
| `device.push_updated` | `actor_id=None`, `actor_source="device"`, label `device` (A3: the device set a new push token itself; [A3-PUSH.md](A3-PUSH.md)) | `app_device` | user_key, kind (never the token) |
| `device.signed_out` | the person | `app_device` | |
| `device.revoked` | admin, staff (`platform`) or system (`directory`, `publish`, `system`) | `app_device` | reason |
| `instance.gateway_set` / `instance.gateway_off` | OPERATOR or staff | `pbx_instance` | admin_url, device_url |

Code- and device-initiated writes go through `SystemSession`, because the vox_app audit policy needs `actor_person_id = vx_pid()`.

---

## 8. vox-api additions

### 8.1 Migration `0011_app_devices.py`

Revision `"0011"`, down revision `"0010"`. Expand-only: server defaults, named constraints, `ix_<table>_tenant_id`. It follows 0002's and 0009's dict pattern. The downgrade drops only what it adds.

| Table / column | Columns | vox_app grants | Policies |
|---|---|---|---|
| `phone_user_link` | PK `phone_system_id` + `user_key` String(40); `tenant_id`, `person_id`, `linked_by`, `linked_by_label`, `created_at`; `ix_phone_user_link_person_id` | SELECT, INSERT, UPDATE, DELETE | `_system` FOR ALL; `_self` SELECT `person_id = vx_pid()`; `_team` FOR ALL `tenant_id IN (SELECT vx_team_tenants()) OR vx_privileged()` |
| `app_device` | `id`, `tenant_id`, `phone_system_id`, `user_key`, `site_id` (refreshed at publish), `person_id` (null when paired), `enrolled_via` (`photonid`\|`pairing`), `pairing_code_id`, `public_key` Text, `key_sha256` String(64) **unique**, `key_alg` String(10), `platform`, `model` String(80), `app_version` String(40), `label` String(80), `wake` String(10) default `none`, `push_token_sealed` Text default `''` (A3), `created_at`, `last_seen_at`, `revoked_at`, `revoked_reason` String(20) default `''`, `revoked_by_label` String(120) default `''`. Checks: `ck_app_device_platform`, `ck_app_device_enrolled_via`, `ck_app_device_wake`, `ck_app_device_revoked_reason` (`''`, `signed_out`, `revoked`, `user_removed`, `person_removed`, `access_removed`, `link_removed`, `org_removed`, `idle`) | SELECT, INSERT, and UPDATE on **(revoked_at, revoked_reason, revoked_by_label, label) only** | `_system`; `_self` SELECT `person_id = vx_pid()`; `_self_insert` INSERT CHECK `person_id = vx_pid() AND tenant_id IN (SELECT vx_my_tenants())`; `_self_update` UPDATE USING/CHECK `person_id = vx_pid()`; `_team` FOR ALL (team or privileged) |
| `pairing_code` | `id`, `tenant_id`, `phone_system_id`, `user_key`, `code_mac` String(64) unique, `hint` String(4), `created_by`, `created_by_label`, `created_at`, `expires_at`, `used_at`, `used_by_device_id`, `canceled_at` | SELECT, INSERT, UPDATE | `_system`; `_team` FOR ALL (redemption uses SystemSession) |
| `gateway_push` | PK `phone_system_id`; `tenant_id`, `instance_id`, `revision` BigInteger default 0, `pushed_revision` BigInteger default 0, `pushed_hash` String(64) default `''`, `pushed_at`, `error` String(300) default `''`, `error_at` | none | `_system` only; added to `test_rls.SYSTEM_ONLY` |
| `pbx_instance.gateway` | JSONB default `'{}'`: `{"kind": "http", "admin_url": "http://10.10.0.60:8782", "device_url": "wss://10.10.0.60:8443/v1/device"}` | existing | existing |
| `pbx_instance.gateway_secret_sealed` | Text default `''` | existing | existing |
| `pbx_instance.gateway_status` | JSONB default `'{}'`: the last `/v1/status` with its time | existing | existing |

`api/app/models.py` gains `PhoneUserLink`, `AppDevice`, `PairingCode`, `GatewayPush` and the three `PbxInstance` fields, mirrored by hand.

### 8.2 `api/app/devices.py` (pure, CRITICAL)

- `parse_public_key(b64url) -> EllipticCurvePublicKey` (SPKI, SECP256R1 only, ≤ 200 characters)
- `key_sha256(spki) -> str`
- `enroll_string(...)`, `pair_string(...)` (byte-identical to the vectors)
- `verify(pub, message: bytes, sig_b64url) -> bool` (64-byte P1363 → `encode_dss_signature` → `cryptography` verify)
- `fresh(t, now) -> bool` (±300 s)
- `normalize_code`, `show_code`, `new_code`, `code_mac(code, key)`, `code_macs(code)` (every key in the rotation list)
- `may_enroll(...) -> Optional[str]`: a refusal code from a table. The codes are `suspended`, `not_linked`, `not_published`, `adopted`, `no_credential`, `no_gateway`, `site_not_reached`, `too_many_devices`, `key_in_use`, `bad_proof`, `stale_proof`.
- `MAX_DEVICES_PER_LINE = 10`, `PAIRING_TTL_S = 900`, `PENDING_CODES_PER_ORG = 50`

### 8.3 Routes (`api/app/routes/devices.py`)

| Method and path | Dependency | Answer |
|---|---|---|
| `GET /tenants/{tid}/me/lines` | `require("vox.self.manage", sites=True)` | `{lines: [{phone_system_id, user, extension, name, site_id, ring, state: ready\|not_published\|adopted\|no_credential\|no_gateway, device_url?}]}`. Only the caller's linked users, read from the **published** version through SystemSession; the draft never leaves. |
| `GET /tenants/{tid}/me/directory` | same | `{people: [{user, name, extension, site_name}]}` from the published version, for transfer targets. No emails or direct numbers. |
| `POST /tenants/{tid}/me/devices` | same | §7.3 |
| `GET /me/devices` | `current_person` | the person's devices across organizations, through vox_app (`_self`) |
| `DELETE /me/devices/{device_id}` | `current_person` | 200 `{revoked_at}`; 404 if not their own. Then the immediate push (§8.4). |
| `GET /tenants/{tid}/devices?user=` | `require("vox.phone.enroll", sites=True)` | devices of users at `visible_sites(db, ctx, "vox.phone.enroll")` |
| `DELETE /tenants/{tid}/devices/{device_id}` | `require("vox.phone.enroll", sites=True, while_suspended=True)` | 404 outside reach |
| `GET /tenants/{tid}/phone-system/links` | `require("vox.phone.enroll", sites=True)` | links and email suggestions for users in reach |
| `PUT` / `DELETE /tenants/{tid}/phone-system/users/{user_key}/link` | same | `PUT {person_id}`: 422 unless the person has direct access and the user is published |
| `POST /tenants/{tid}/phone-system/users/{user_key}/pairing-codes` | same | 201 `{id, code, payload, app_link, expires_at, expires_in}`, shown once (`app_link`, `expires_in`: A3 lane Q, docs/A3-ANDROID.md §9) |
| `GET /tenants/{tid}/phone-system/pairing-codes` | same | pending codes: hint and expiry, never the code |
| `DELETE /tenants/{tid}/phone-system/pairing-codes/{id}` | `…, while_suspended=True` | |
| `POST /devices/v1/pair` | none | §7.3 |

**`deps.require(capability, sites=False, while_suspended=False)`:** with `while_suspended=True` the dependency uses a `tenant_ctx` variant that skips only the suspended-organization write refusal. Removed organizations stay 404. Such dependencies are recorded in `deps.WHILE_SUSPENDED`, and a test asserts it holds only the two DELETE routes above. `REQUIRED`'s `(capability, sites)` tuple is unchanged.

**Throttles** (each cleared in `conftest.clean()`):

| Name | Limit | Keyed by |
|---|---|---|
| `pair_ip` | `Throttle(10, 60)` | `.check(request)` |
| `pair_all` | `Throttle(600, 60)` | `.allow("all")` |
| `pairing_make` | `Throttle(30, 3600)` | tenant id |
| `enroll` | `Throttle(20, 3600)` | `sub` |

**`tests/api/test_devices.py` covers:**
- enrollment: each refusal code; a partner grant refused; suspended 403; sign-out while suspended 200;
- pairing: single use under two concurrent requests; expiry; a new code cancels the old one; a uniform 404; the throttles;
- 404 across organizations and for strangers; 401 without a token; a plain user gets 403 on admin routes; a site-limited admin's scope;
- the audit rows, with no key or code in detail;
- RLS through `as_person`: a user sees only their devices; a person cannot `UPDATE app_device SET user_key`;
- **a canary:** a known password sealed in `engine_secret` never appears in any response body or log line (caplog).

### 8.4 Registry, push and status (`api/app/gateway/`)

- **`registry.build(domain, doc, devices, links, secret_for) -> (snapshot, content_hash)`** (pure, CRITICAL).
  - Lines are the published document's users with at least one active device. Tombstones are revoked devices younger than 30 days.
  - `credential` is unsealed only through `secret_for`, called inside the build.
  - `content_hash` = HMAC-SHA256(gateway secret, canonical JSON of the snapshot without `revision` and `issued_at`).
  - Also `seal(secret, instance_id, domain, revision, plaintext) -> envelope`.
- **`sync.bump(s, phone_system_id)`** marks the phone system due. **`sync.push(s, ps)`**:
  1. take `pg_advisory_xact_lock` for the phone system (as `sync.pull()` does);
  2. read through SystemSession;
  3. build;
  4. set `revision = max(revision + 1, unix_ms)` after the reads;
  5. seal and commit;
  6. `PUT` with a 3 s timeout;
  7. on 200, set `pushed_revision`/`pushed_hash` only if newer;
  8. on 409, set `revision = current` and retry next tick;
  9. on failure, record a plain-sentence `error` and keep details in the log.
- **Immediate push:** every device route that revokes or enrolls commits, then pushes in a FastAPI `BackgroundTasks` (one uvicorn process). This is the "refused within seconds" path.
- **Worker** (`worker.engine_jobs`, **first**, because a publish can hold a tick for up to 310 s):
  - `run_job("gateway registry", sync.push_due)` every tick (15 s);
  - `run_job("gateway sweep", sync.sweep)` every 300 s. The sweep rebuilds every phone system on a gateway instance and pushes when the hash differs (this catches a missed bump), compares `GET /v1/registry` revisions (this catches a gateway that lost its disk), polls `/v1/status` into `pbx_instance.gateway_status`, writes `app_device.last_seen_at` from `/v1/devices/seen` when it is newer by 5 minutes or more, and revokes browser devices unseen for 30 days as `idle` (**Connor: confirm the 30 days**).
- **`HttpGateway(url, secret)`** in `client.py`: `put_registry`, `delete_registry`, `revisions`, `status`, `seen`; timeout 3 s, connect 2 s. Plain `http://` only to `_inside` addresses (VOX-A-10).

### 8.5 Revocation hooks

| Cause | Where | Reason |
|---|---|---|
| Person removed, or turned inactive by `upsert_person` | `directory/projection.py` (CRITICAL), in the sync transaction, beside the IntegrationToken revocation | `person_removed`; their links deleted |
| A person's access row in an organization removed (`person:org`), and on a whole-person removal | projection | `access_removed`; links in that organization deleted |
| Organization removed | projection `remove("organization")` | `org_removed`; pairing codes canceled; links deleted |
| User gone from the newly ready version | `engine/service._publish` after `ready` (and `_fail` after restoring), through `sync.after_publish` | `user_removed`; links deleted; `app_device.site_id` refreshed; bump |
| Link removed by an admin | link route | `link_removed` |
| Signed out, or revoked by an admin | device routes | `signed_out` / `revoked` |
| Browser device unseen 30 days | sweep | `idle` |

Each cause bumps the phone system. A restored (undo) version never re-enables a revoked device; a test proves this.

### 8.6 Operator commands (`api/app/manage.py`) and the dashboard

| Command | What it does |
|---|---|
| `set-gateway <instance> <admin_url> <device_url> < secret` | Proves the secret with a signed `GET /v1/status`, whose `instance_id` must match, then seals it and audits `instance.gateway_set`. `admin_url` must pass `_inside`. `device_url` must be `wss://`, its host a name or an IPv4 address (an IPv6 one is refused everywhere: the web's CSP cannot list it, §13.4), and in production a private-address `device_url` is refused (Chrome Local Network Access, SPIKES §2a). |
| `set-gateway <instance> off` | `DELETE` every domain, then clear the fields; audit `instance.gateway_off`. This is the instance kill switch. *(As built, the fields are cleared first, and `off` is refused while a version is queued or publishing there: P3 "Built".)* |
| `gateway-push <organization id>` | Push now. The dev stack has no worker. |
| `gateway-sweep` | Run the sweep once. |
| `gateway-status <instance>` | Prints the status with no secrets. |
| `pairing-code <organization id> <user key>` | Prints a code once, for the harness to pipe. It is never shown on a terminal by hand. |

`dashboard._phones` leaves out registrations whose `profile` is `apps` and reports them as `apps` separately (`tests/unit/test_dashboard.py`).

*(Since Step 5 WP6 the Dashboard's Phones card is the monitor's: `dashboard._phones` and its unit test are gone. An app registration (the instance's app profile, or a `PhotonVox-Gateway/` User-Agent) is classed `app` in `app/monitor/classify.py`, never makes a desk phone online, and is counted as `apps` by `app/monitor/pane.py` `phones`; tested in `tests/unit/test_monitor_pane.py` and `tests/api/test_monitor_pane_api.py`.)*

---

## 9. Where calls ring (P4)

### 9.1 Document and contract

- `api/app/document/model.py` `User` gains `ring: Literal["everywhere", "app", "desk"] = "everywhere"`, with a comment citing §18a, decision 20 and this plan's D10.
- Regenerate `contract/phone-system/schema.json` (`test_contract.py`).
- Add `contract/phone-system/app-users.sample.json` (one user per value). **`small-office.sample.json` is not changed.**

### 9.2 Validation and policy

- `validate.problems(..., adopted: bool = False)`: a non-default `ring` on an adopted phone system is `Problem("users.<uid>.ring", "ring_not_available", "Where calls ring can't be changed on this phone system yet.")`. Every caller passes `ps.adoption is not None`.
- "App only with no device" and "desk only with no desk phone" are API warnings, not Problems, because the document cannot see devices.
- `policy.py`: no change. `touched_sites` already scopes the change to the user's site; a test proves it.

### 9.3 Compiler and builder

- **Compiler:** `compile_plan` adds `**({} if u.ring == "everywhere" else {"ring": u.ring})` beside the voicemail flag. The golden file and adopted meaning hashes stay unchanged.
- **Builder** (`fusionpbx._Builder.extension`, CRITICAL):
  - when `self.a is None` (not adopted), write `dial_string = APP_DIAL_STRING.format(ext=…, domain=…)` if `ring == "app"`, and `None` otherwise, on **every** row. The writer updates only named columns, so switching back clears it.
  - when adopted, never emit the column (D11).
  - `APP_DIAL_STRING` is FusionPBX's default (from L0) with only its contact part changed to `${sofia_contact(apps/<ext>@<domain>)}`.
  - `check_dial_string()` fullmatches that one rendering and refuses anything else (the C1 precedent); the extension is already constrained to `^[1-8][0-9]{1,4}$`.
- `desk` writes nothing (D10).
- If L0 finds PhotonVox-built rows hold `''` rather than `NULL`, emit `''` for the default, so existing rows are not rewritten.
- A hand edit of `dial_string` on a PhotonVox-built extension shows as drift ("changed").
- `api/tests/api/fpbx.py` gets `cols.setdefault("dial_string", [None])` if the sample build does not carry the column.

### 9.4 Web

`web/src/api/types.ts` `DraftUser.ring?`. In `web/src/pages/Users.tsx`, a "Where calls ring" select with three choices: Everywhere, PhotonVox app only, Desk phone only. Choosing "app only" for a user with no active device shows: "Calls will go to voicemail until this person sets up the app."

### 9.5 Optional (P13): the user changes their own ring setting

`PUT /tenants/{tid}/me/lines/{user_key}/ring` (`vox.self.manage`, own linked line only):
1. Copy the **published** version's document with only `users.<key>.ring` changed.
2. Validate it and queue it as a new version (note: "where calls ring changed by <name>"). The busy lock answers 409.
3. Patch the same field in the draft if that user is there.
4. Audit `phone_user.ring_changed`.

It never publishes an admin's unfinished draft. A test asserts the two versions differ in exactly that field.

### 9.6 Built (P4, 2026-12-11): where it differs from 9.1–9.4

- **One app-only dial string for every extension.** L0's template (SPIKES §2e) uses FreeSWITCH's own `${dialed_user}@${dialed_domain}`, expanded when the extension is dialed, so `APP_DIAL_STRING` is a constant, not a `.format(ext=…, domain=…)` rendering:
  `{sip_invite_domain=${domain_name},leg_timeout=${call_timeout},presence_id=${dialed_user}@${dialed_domain}}${sofia_contact(apps/${dialed_user}@${dialed_domain})}`.
  `check_dial_string()` accepts only `None` and that string, exactly (the default spelled out, `''` and every other profile are refused).
- **NULL for the default.** Every row on staging holds NULL (SPIKES §2e), so the builder names `dial_string = None` on every non-adopted extension. The first publish after this change rewrites no existing row (an API test proves it). `tests/api/fpbx.py` needed no change: the sample build now carries the column.
- **Only where the engine serves the app (A1 lands dormant, §1).** `Context.apps` comes from `service.serves_apps(instance)`, which is true only when the instance has a gateway (`pbx_instance.gateway`, §8.1, set by `manage set-gateway`). Elsewhere a non-default `ring` is the same `ring_not_available` problem as on an adopted phone system, so it is never published. The column arrives with migration 0011; P2 switched `serves_apps` from `getattr` to the column (2026-12-11). No instance has a gateway until an operator sets one, so no instance serves the app on its own. A version queued while the engine served the app fails without touching the engine if the gateway is turned off before the worker publishes it (an API test proves this).
- **`adopted` and `apps` in the phone-system summary.** `GET /tenants/{tid}/phone-system` gains `adopted` (`ps.adoption is not None`) and `apps` (`serves_apps`). The Users page shows the "Where calls ring" column only where it is a choice (`apps` and not `adopted`). Elsewhere it shows the column only while a user holds a refused value, offering only the way back, so production's Users page is unchanged. On an adopted phone system, "everywhere" shows as "As set on the engine", because a dial string set by hand there is kept (D11). A problem on a user's `ring` shows under their choice.
- **A 911 call-back must reach the desk phone.** A user's `caller_id`, or else their site's emergency number, is what their 911 calls show, so it is the number a PSAP calls back. "App only" still lets the desk phone place calls, 911 included. Validation therefore refuses `ring == "app"` with `Problem("users.<uid>.ring", "ring_emergency_callback", …)` for a user whom a number rings directly (open or closed) when that number is a call-back number: any site's emergency number, or any user's `caller_id`. A call-back through a ring group or a menu reaches others too and is not refused. The mirror case, a desk-only user who called 911 from the app, is left for Connor (§17 #19).
- **App only does not hold for ring groups and pages yet (open; L2 settles it).** FusionPBX 5.5's `app/ring_groups/index.lua` dials a member that is an extension with `sofia_contact */<ext>@<domain>` and never reads the extension's dial string, so **a ring group still rings an app-only member's desk phones**. `page.lua` originates `user/<ext>@<domain>`, which does use the dial string, so **a page reaches only the app**, and the gateway refuses pages (D16). An app-only person then gets no pages anywhere. The builder writes such members as bare extensions, like any other member (`test_engine_build.py` pins this). L2 proves both on staging (proof 9) and settles the fix before GATE A1a:
  - for groups, a likely fix is to write an app-only member as the non-extension destination `user/<ext>@<domain>`. `ring_groups/index.lua` passes that through as a dial string, so the dial string applies. But that member then skips the script's do-not-disturb, forwarding and not-registered handling, and the whole group gets `ignore_early_media`;
  - for pages, whether an app-only member's desk phone should take pages is for Connor (§17 #20).
- **The note under "app only" follows where unanswered calls go.** The note reads "Calls will go to voicemail until this person sets up the app." only when the site sends unreachable calls to voicemail and the user's voicemail is on. Otherwise it reads "Calls will go unanswered until this person sets up the app." (the site hangs up, or there is no box to take the call). The warnings themselves wait for P2: "app only with no device" and "desk only with no desk phone" need the device list (§8.3). Until then the API returns no warning, and the note shows under every app-only choice. P2 or P10 narrows it to people with no active device. *(P10, 2026-12-12: narrowed in the web, for whoever may read `GET /tenants/{tid}/devices`, §13.7.)*
- **Desk only stays the gateway's.** The plan carries `"ring": "desk"` and the builder writes nothing for it. P3's registry build must leave a desk-only user's devices unregistered (D10).
- **The kill switch and app-only users (for P3).** After `set-gateway <instance> off`, an app-only user's extension keeps the `apps`-only dial string, which now reaches nothing, so their calls go to voicemail or unanswered. Their phone system cannot be published again until each such user is set back to everywhere, because `ring_not_available` applies again. P3 decides how to handle this: refuse `off` while any phone system on the instance has a non-default `ring`, or publish those phone systems with everyone ringing everywhere. L2 proof 16 checks the result. *P3 (2026-12-12): both. `off` is refused while a published user rings `app` or `desk`, naming them; `off reset-ring` first publishes those phone systems with them ringing everywhere (P3 "Built"). After the review, `off` is also refused while any phone system on the instance has a version queued or publishing, and a version that rings anyone elsewhere fails, the previous one put back, if the gateway went away while it was publishing.*

---

## 10. vox-gateway (Go, `gateway/`)

### 10.1 Layout

```
gateway/
  go.mod                         github.com/ConnorEhrgood/photonvox/gateway; go 1.27; sipgo v1.7.5, coder/websocket v1.8.16;
                                 test only: santhosh-tekuri/jsonschema/v6
  cmd/vox-gateway/main.go        wiring only; signal.NotifyContext(SIGINT, SIGTERM); slog.NewJSONHandler
  cmd/vox-gateway-testbed/       gateway + fakefs on localhost (tests only, never shipped)
  internal/config/               environment and credentials, refusal rules, Version via -ldflags
  internal/protocol/             envelope, messages, strict decode, limits, close codes; contract tests; fuzz
  internal/devauth/              SPKI P-256 parse, P1363 verify, connect string, per-socket nonce          [100%]
  internal/registry/             open/seal, revision rule, persistence (writeDurable), indexes, tombstones  [100%]
  internal/admin/                admin HTTP: signature verify + replay (port of vox_agent verify/Replay/plausible)
  internal/session/              device hub: one session per device, replace 4409, revoke.go (signed_out, 4410)
  internal/sipua/                sipgo over WS to 127.0.0.1: registrations, dialogs, pin(), REFER, INFO, re-INVITE
  internal/calls/                per-device call table and the bridge between sessions and sipua
  internal/turn/                 coturn REST credentials
  internal/limits/               token buckets; emergency classification and exemption                     [100%]
  internal/agentclient/          signed client for vox-agent `live` (park slots; presence in P11)
  internal/presence/             (P11) polls `live` while someone watches; diff; per-domain fan-out          [100%: derive.go, presence.go]
  internal/status/               counters, /run/vox-gateway/status.json heartbeat, status JSON
  internal/logx/                 JSON handler with redaction and number masking
  internal/push/                 Pusher interface + NoPush (A3)
  internal/fakefs/, internal/fakedevice/   test only
  scripts/build.sh               CGO_ENABLED=0 GOFLAGS=-buildvcs=false go build -trimpath -ldflags "-s -w -X …Version=<sha>"
  scripts/cover-gate.sh          100.0% statements on the [100%] packages and session/revoke.go
  install.sh, vox-gateway.service  (P9)
```

The starting point is `spikes/a0-gateway/main.go` (`registerLoop`, `onInvite`, `call`, `pin()`). It is ported, not copied: its `InsecureSkipVerify` and `SIP_DEBUG` (which prints full SIP) do not carry over.

### 10.2 Configuration

The environment file is `/etc/vox-gateway.env`, non-secret only. Credentials come through systemd `LoadCredential=` from `/etc/vox-gateway/credentials/` (root 0600) and are never in the environment.

| Variable | Staging value | Refused when |
|---|---|---|
| `VOX_GATEWAY_INSTANCE_ID` | the dev stack's staging instance id | not a UUID |
| `VOX_GATEWAY_PUBLIC_LISTEN` | `10.10.0.60:8443` | missing |
| `VOX_GATEWAY_PUBLIC_NAMES` | `10.10.0.60:8443` | missing |
| `VOX_GATEWAY_ORIGINS` | `http://localhost:5183` (a missing Origin is allowed, for native apps) | contains `*` |
| `VOX_GATEWAY_ADMIN_LISTEN` | `10.10.0.60:8782` | a wildcard or a public address |
| `VOX_GATEWAY_FS_WS` | `ws://127.0.0.1:5091` | the host is not loopback |
| `VOX_GATEWAY_STUN_URLS`, `_TURN_URLS`, `_TURN_TTL` | `stun:10.10.0.60:3478`; `turn:…:3478?transport=udp`, `…tcp`, `turns:…:5349`; `4h` | |
| `VOX_GATEWAY_AGENT_URL` | `http://10.10.0.60:8780` (reached over `lo`) | not an inside address |
| `VOX_GATEWAY_PARK_CODE`, `_PICKUP_TEMPLATE` | from L0: `*5900`, `*{slot}` (P1, 2026-12-11: a slot is the valet slot's digits, `5901`–`5999`, so `*{slot}` dials `*5901`; SPIKES §2e) | pattern mismatch |
| `VOX_GATEWAY_EMERGENCY` | extra emergency numbers (911 and 933 are built in) | |
| `VOX_GATEWAY_REGISTRY_MAX_SILENCE`, `_DRAIN_MAX`, `_MAX_SESSIONS`, `_LOG_LEVEL` | `168h`, `300s`, `5000`, `info` | |

| Credential file | Refused when |
|---|---|
| `secret` | shorter than 32 characters |
| `previous-secret` (optional, for rotation) | shorter than 32 characters |
| `turn-secret` | shorter than 32 characters |
| `agent-secret` | shorter than 32 characters |
| `tls.crt`, `tls.key` | missing (there is no plaintext mode) |

`STATE_DIRECTORY` comes from systemd (0700). The TLS certificate is reloaded every 60 s when its mtime changes, so a renewal needs no restart.
*As installed (P9b, §12.5 as built): the unit loads the pair with `LoadCredential=`, which systemd copies at start, so the reload never sees a
renewal there; a renewal is `gateway/install.sh … --when-idle`.*

### 10.3 Registry store

**Applying a `PUT`:**
1. Check the signature (header before body), then the size.
2. `instance_id` must equal the configured one.
3. The revision must be greater than the current one (a DELETE's revision counts: the gateway keeps it after dropping the domain).
4. Open the seal with `secret`, then `previous-secret`, and validate against the schema, then against the rules across fields: the snapshot matches its envelope and URL; device ids, public keys, line users and extensions are unique; lines are exactly the users with an active device; no other domain holds one of its device ids (P1, 2026-12-11; gateway README "Rules across fields", cases in `contract/gateway/v1/semantic/`).
5. Write the **envelope as received** to `$STATE_DIRECTORY/registry/<domain>.json` (0600, fsync, then rename: Guard's `writeDurable`). Plaintext never touches disk.
6. Swap the in-memory index (`device_id → (domain, device)`, `(domain, user) → line`) atomically.
7. Reconcile:
   - devices no longer `active`: send `signed_out` and close 4410, mark their ringing calls 480, BYE their answered calls **except an emergency call in progress** (D15; the session closes after it ends, and new calls are refused), then `REGISTER Expires: 0`;
   - lines whose extension or credential changed: re-register;
   - lines that became `desk`: unregister their devices;
   - devices on lines that changed: send `line`.

**At start:** load and open every domain file. A file that will not open leaves that domain empty and makes `/readyz` 503 until a push arrives.

**Max silence:** if no authenticated admin request has arrived for `REGISTRY_MAX_SILENCE` (default 7 days), new connects get `ready` with `line.state = unavailable, reason = registry_stale`, and calls already up continue. The sweep's signed GET every 5 minutes resets the clock. **Connor: confirm.**

### 10.4 Device sessions

**Before the upgrade:**
- the subprotocol is required;
- `Origin` must be in the allowlist, or absent;
- per IP (IPv6 by /64): at most 20 sockets and 30 upgrades a minute;
- at most 10 failed connects per 15 minutes, then 4429 for 15 minutes;
- *(2026-12-22, December audit VOX-B-12)* an address a device has proven itself from in the last 24 hours gets 200 sockets and 300 upgrades a
  minute and is never blocked for failed connects: an office shares one address, and a 911 call needs the same connection. A device id that
  keeps failing counts once in the 15 minutes, so one broken app does not block an address either;
- `MAX_SESSIONS` overall.

**After the upgrade:**
1. Send `hello` with a 32-byte nonce from `crypto/rand`, held by the socket (single use, 30 s).
2. Wait at most 10 s for `connect` (4408 otherwise).
3. Verify: the device is in the index, the SPKI is P-256, and the signature is valid over `photonvox-connect.v1\n<device_id>\n<nonce>\n<host>` for one of `PUBLIC_NAMES`.
   - A tombstone with a valid signature gets `signed_out` and close 4410.
   - Anything else gets close 4401. That includes unknown device, bad signature, wrong host, wrong curve and DER encoding.
4. One session per device: a newer one replaces the older (4409) and takes over the calls listed in `resume`. `ready.calls` lists every call the gateway holds for the device (up to 16, §10.7).
5. Ack with `ready`, then register the device if it is registrable (§10.5).

**While the session lasts:**
- the device's state is checked on every request (revocation applies to open sessions at once);
- requests are answered one at a time, in the order sent, except an emergency call's: a `call` to a number FreeSWITCH's emergency route
  takes (911 or 933, `Kept`, never 112 or another number that may be an extension) and every later request naming it, and `ice`, are
  answered at once on a lane of their own (P6c, 2026-12-12; P6's notes, "P6c");
- messages are limited to 20 a second (burst 40);
- frames larger than 64 KiB close the session with 4413.

**On close:** a 30 s grace for `resume` of calls, then BYE, **except an emergency call**: it stays up until the far end hangs up or the device sends `bye` for it, even when a newer session's `resume` leaves it out (D15; P1, 2026-12-11). A browser device stays registered for 60 s, then `Expires: 0` (D12).

### 10.5 SIP towards FreeSWITCH (`apps` profile, 127.0.0.1)

- **Connection:** one sipgo UA with one WS connection to `VOX_GATEWAY_FS_WS`, redialed with backoff from 0.5 s to 10 s. User-Agent `PhotonVox-gateway/<version>`.
- **Registrations**, one per registrable device:
  - To and From `sip:<ext>@<domain>`;
  - Contact `<sip:pv-<device id hex>@127.0.0.1;transport=ws>`;
  - a **stable Call-ID** `<device_id>@vox-gateway`, so a re-register after a reconnect replaces the old registration instead of adding one;
  - Expires 300, refreshed at 240 s ±10%;
  - digest with the line's credential;
  - paced at 50 a second or less across the instance (P6, 2026-12-12: 50 registrations, each a REGISTER and its digest, so up to 100
    REGISTER requests a second).
- **Registrable** means: connected, or in the 60 s grace; the line has a credential; `ring != desk`; the domain is in the index. In A3 this extends to `wake != none` devices unseen for less than 30 days.
- **Refusals:** a 403 on REGISTER marks the line `unavailable` (`credential_refused`). It is counted and retried after 5 minutes.
- **Fallback:** if L1 shows FreeSWITCH does not fork correctly to several contacts over one connection, `sipua` switches to one WS connection per device. Callers do not see the difference.
- **Pinning:** every in-dialog request goes over the gateway's own connection, rewriting FreeSWITCH's UDP Contact as the spike's `pin()` does (SPIKES §2b).
- **Outgoing INVITEs are built from fixed fields only:** Request-URI `sip:<to>@<device's domain>`, From the line, Contact the device, the device's SDP as the gateway rebuilt it. No device-supplied header is ever copied. *(2026-12-22, December audit VOX-B-7: `internal/sdp` checks and rebuilds every offer and answer of a device: `call`, `pickup`, `answer`, `reoffer` and the ack of a remote re-offer. Before, the text passed through, so a signed-in app could hand FreeSWITCH what crashes its parser. A refusal is `bad_request` and the log event `sdp_refused` with a reason word.)* Caller ID, `toll_allow`, call classes, the block route and 911 routing all come from FreeSWITCH's own rules for the authenticated extension.

### 10.6 Calls

**Incoming INVITE** for `pv-<hex>`:
1. Unknown contact user: 404.
2. Auto-answer markers (`Call-Info: …answer-after`, an intercom or auto-answer `Alert-Info`): 480 (D16).
3. Device not connected: 480. This is where `Pusher.Wake` plugs in at A3; `NoPush` in A1.
4. The device already has 3 calls: 486.
5. Otherwise: 100, then 180 at once, then `ring` with the offer and fresh TURN credentials. Its `from` is `protocol.NormalizeCaller` of the From header's user part and display name, so an odd caller ID (none, spaces, `%2B`, a long or tab-holding name) never stops the ring (P1, 2026-12-11; calling README "Caller ID").
6. `answer`: 200 OK with the device's SDP, then wait for the ACK.
7. `decline`: 486 (busy) or 603 (decline).
8. A CANCEL from FreeSWITCH gives `cancel`, with reason `answered_elsewhere` when the Reason header is `SIP;cause=200`, otherwise `caller_gone`.
9. The gateway gives up at 120 s with 408. FreeSWITCH's `call_timeout` of 30 s normally ends ringing first.

**Outgoing `call`:**
1. Validate `to`; apply limits (§10.7).
2. INVITE, answering a 401 or 407 with digest.
3. 18x gives `progress` (with SDP if present). 2xx gives ACK, then `answered`. Any final status of 300 or more gives `bye {reason: failed, sip_status}`.

**Mid-call:**

| Action | SIP |
|---|---|
| `reoffer` from the device (hold, resume, ICE restart) | in-dialog INVITE; the 200's SDP is the ack result |
| re-INVITE from FreeSWITCH | `reoffer {purpose: remote}`; the ack's SDP goes in the 200. A body-less re-INVITE is answered with the device's last SDP. |
| `dtmf` | INFO `application/dtmf-relay` |
| blind `transfer` | REFER `Refer-To: <sip:<to>@<domain>>`; NOTIFY sipfrag gives `transfer_progress`; FreeSWITCH's BYE gives `bye {reason: transferred}` (P6c: under the `apps` profile's confirm-blind-transfer FreeSWITCH sends no BYE after the transfer's 200, so the gateway hangs up the transferor at once and tells `bye {reason: transferred}` before the ack; an attended transfer's BYE is still FreeSWITCH's). Transfer targets are validated like dialed numbers, and FreeSWITCH applies the transferor's call class (L2 proves it). (As built, 2026-12-12: never an emergency call, `not_allowed`; a BYE before the REFER's answer is told after it, `remote_hung_up` when the REFER failed. P6b, 2026-12-12: the ack is the transfer's result, not the 202, and the bye waits for it; the domain is always the line's. P6's notes, "P6b".) |
| attended `transfer` | REFER on call A with `Replaces=<B's Call-ID;to-tag;from-tag>` taken from the gateway's own dialog B |
| `park` | blind transfer to `PARK_CODE` (the auto slot). The gateway compares `live.parked` before and after, up to 3 s; exactly one new slot is answered as `{slot}`, otherwise `null`. **It never transfers to a specific slot**, because a valet code that names an occupied slot retrieves that call (to confirm in L0). (As built, 2026-12-12: parks in a domain take turns; the ack goes out within 6 s of the request's arrival; FreeSWITCH's BYE of the parked leg is told at once, before the ack; never an emergency call. P6's notes. P6c: with the `apps` profile's confirm-blind-transfer FreeSWITCH keeps the transferor, so the gateway hangs it up once the REFER is accepted, and the device still hears `bye {transferred}` before the slot.) |
| `pickup` | INVITE to `PICKUP_TEMPLATE` with the slot, like `call` |

**Ownership:** the call table is keyed by (device, call_id). A request naming any other call gets `unknown_call`, even on the same line.
(P6, 2026-12-12: a device's own call that ended in the last 2 minutes gets `call_gone`, as §6.2's `answer` row says.)

### 10.7 Limits (all in memory, one process)

| Scope | Limit |
|---|---|
| Per device | 10 call attempts a minute; 3 calls at once |
| Per extension | 20 attempts a minute |
| Per organization | 200 attempts a minute |
| Sessions | per §10.4 |

**Emergency numbers bypass every call limit, the drain refusal and the device call cap.** A number counts as emergency when its digits, after normalization, match `^[1-9]?(911|933)$`, equal `112`, or are listed in `VOX_GATEWAY_EMERGENCY`. These calls still need an authenticated session. A broad match is harmless: it exempts a call from limits but never changes its route.
(P6 review, 2026-12-12: D15 does **not** use this match. 112, 1911 to 7911 and 1933 to 7933 may be extensions, so the calls the gateway
never ends are only 911 and 933 after an optional 8 or 9 and an optional `*NN`, plus `VOX_GATEWAY_EMERGENCY`: `limits.Emergency.Kept`.)

**The one bound on emergency calls** (P1, 2026-12-11): the gateway never holds more than 16 calls for one device (`protocol.MaxListedCalls`), emergency calls included, and refuses a 17th call of any kind with `too_many`. That is the most `connect.resume` and `ready.calls` can list (`limits.calls` at its most, 10, and six emergency calls beside them), so a reconnecting device always gets every call back. **Lead: confirm.**

### 10.8 Status, metrics, logs

`GET /v1/status` (signed):

```json
{"version": "<sha>", "started_at": "…", "instance_id": "…", "draining": false,
 "registry": {"domains": 1, "devices": 4, "lines": 3, "stale": false, "last_admin_contact": "…"},
 "fs": {"connected": true, "since": "…", "registrations": {"ok": 3, "failed": 0, "pending": 0}},
 "sessions": 2, "calls": {"active": 1, "setup": 0, "since_start": {"answered": 31, "failed": 1, "canceled": 4}},
 "security_5m": {"auth_failures": 0, "rate_limited": 0, "blocked_ips": 0},
 "turn": {"issued_5m": 3}, "tls": {"not_after": "…"}, "presence": {"watchers": 0, "last_poll_ok": null}}
```

**Heartbeat:** the same counters are written to `/run/vox-gateway/status.json` every 5 s (`install.sh --when-idle` reads it). There is no Prometheus endpoint until a scraper exists.

**Logs:**
- JSON lines on stdout (`slog.NewJSONHandler`) with `ts`, `level`, `service=vox-gateway`, `request_id` (the session or call id), `org_id`, `device` (first 8 hex), `call`, `event`, and the SIP status.
- **Never logged:** SDP, ICE candidates, SIP message text, Authorization or WWW-Authenticate headers, credentials, TURN secrets or credentials, nonces, signatures, pairing data.
- Outside numbers are logged as their last 4 digits only. A device's IP is logged only on refused connects.
- No SIP trace switch exists.

### 10.9 Restart, TURN, push hook

**SIGTERM drains:**
1. The public listener refuses upgrades with 503.
2. Idle sessions get `going_away` and close 1012.
3. INVITEs to devices get 480, so the desk phone or voicemail carries on.
4. New outgoing calls get `draining`, **except emergency calls**.
5. Wait for active calls, up to `DRAIN_MAX`.
6. Unregister everything (paced) and exit 0.

The unit sets `TimeoutStopSec = DRAIN_MAX + 60 s` and `KillMode=mixed`.

**On a crash,** media keeps flowing between the device and FreeSWITCH, but in-call control is lost. P12 documents this in OPERATIONS.md.

**TURN:** credentials are minted in `ready`, in each `ring` and on `ice`. The username is `<unix expiry>:<random 8 hex>` (opaque: no device or tenant in coturn's logs). The credential is base64(HMAC-SHA1(turn secret, username)). The TTL is 4 h, so long relayed calls are not cut when an allocation refreshes. L2 checks refresh behavior with a short TTL.

**Push:** `push.Pusher { Wake(ctx, device, call) error }` with `NoPush`. In A1 it is never reached except by a test with a fake pusher.

### 10.10 Tests (all with `-race`)

**Unit:**
- protocol: every contract sample, strict decode, fuzz;
- devauth: vectors and every negative;
- registry: seal vectors, tamper, wrong AAD, foreign instance, revision rule, an equal but different body gets 409, every `contract/gateway/v1/semantic/` case (the rules across fields and DELETE's kept revision), persistence round trip with 0600/0700 checked, "no plaintext on disk", tombstones;
- admin: unsigned, stale, replayed and wrong-path requests refused before the body is read; body cap; ported from `agent/tests/test_vox_agent.py`;
- limits: the emergency exemption across number forms;
- config: each refusal;
- logx: redaction canaries;
- turn: the vector.

**fakefs**, a sipgo server on an `httptest` WebSocket:
- digest-challenges REGISTER and INVITE with a per-test **canary** password, and stores contacts by Call-ID;
- forks an originate to every contact of a user and cancels the losers with `Reason: SIP;cause=200`;
- answers with canned WebRTC SDP;
- puts a UDP Contact in its responses (exercising `pin()`) and retransmits the 200 until ACKed;
- handles REFER with and without Replaces and sends NOTIFY sipfrag;
- sends re-INVITE and BYE;
- can drop the connection, answer 403, answer slowly, or report a parked slot through a fake agent.

**Scenarios:**
1. register on connect; unregister after the 60 s grace;
2. incoming answered, declined, canceled, and answered elsewhere; incoming from each caller ID in `contract/calling/v1/vectors.json` `callers` rings with that `from`;
3. INVITE to a disconnected browser device gets 480;
4. outgoing with 407, answered and canceled; a `to` containing `@` is refused and no INVITE is sent;
5. hold, resume, and a remote re-offer;
6. blind and attended transfer (the exact `Refer-To` and `Replaces` asserted); P6b: `transfer_test.go`, the ack on the result (done, failed, none, after
   FreeSWITCH's BYE, within the budget, the transferor hung up; after its review, the BYE answered before it was recorded, a result after
   the ack, an earlier REFER's late result, and a refused number under FreeSWITCH's default blind transfer), and `domain_test.go`, park and
   transfer on a call FreeSWITCH sent (its To on 127.0.0.1) using the line's domain;
7. park (slot learned, and slot null when two appear) and pickup; `park_test.go`: the parked leg's `bye` before the ack, two parks at once,
   a park after one that gave up, the budget, emergency calls, and a BYE, a hangup or a drop while the REFER is out;
8. call ownership across two devices on one line;
9. revocation mid-ring and mid-call;
10. revocation during a call to `911` (fake only): the call stays until BYE, then `signed_out`;
11. rate limit reached, then `911` still reaches the fake;
12. an auto-answer INVITE gets 480;
13. replace (4409) moves resumed calls;
14. FreeSWITCH connection dropped: paced re-register with no duplicates (stable Call-ID);
15. SIGTERM drain: emergency allowed, others refused, exit after the last call;
16. restart from disk with no push;
17. max silence reached;
18. two domains: the Request-URI stays in the device's own domain;
19. a push with a foreign instance or an old revision is refused;
20. 200 fake devices connected (memory per device recorded);
21. **the canary sweep:** the password, `a=fingerprint`, `a=candidate`, `Authorization` and the TURN credential never appear in any device frame or log line.
22. (P11) presence through the whole gateway: desk phones and devices, ring, answer, park and pickup, two domains apart, unwatch, a replaced,
    dropped or signed-out session (during 911, D15), not offered without the feature, a change within 3 s on presence's own clocks, an
    outside call on a carrier's profile whose caller ID is a colleague's extension (not taken for that colleague), and a 911 call sent
    right behind a watch that vox-agent cannot answer (answered as fast as without it) (`internal/calls/presence_test.go`); P6c: stale
    states, told to a watch that asked (`presence_watch {stale: true}`) and current again when vox-agent answers, and nothing to one that
    did not (`TestScenario22StaleStates`).
23. (P6c) an emergency call never waits behind the device's other requests: a 911 call sent while a transfer waits for its result
    (confirm-blind-transfer, a target that rings 3 s), while a park looks at the lot, and while a cold watch and a pickup wait on a slow
    vox-agent reaches fakefs and is acked within 500 ms, and so are the `ice` before it and its bye; ordinary requests sent during a
    transfer's wait are answered after it, in order (`internal/calls/urgent_test.go`; the lane itself in `internal/session/urgent_test.go`).

**Coverage gate:** Go measures statements, not branches. The `[100%]` packages are kept small, each branch is a table row, and BUILD-LOG records the gap honestly.

---

## 11. `@photonvox/calling` (`packages/calling/`)

### 11.1 Layout

```
packages/calling/
  src/core/                      no DOM (tsconfig.core.json)
    index.ts
    protocol/messages.ts         types mirroring contract/calling/v1 (kept by hand)
    protocol/guard.ts            zero-dependency runtime checks for every incoming message        [100%]
    protocol/envelope.ts         ids, ts, ack bookkeeping and timeouts
    device/keys.ts               KeyStore {get, put, remove}; Signer {publicKeySpki(): Uint8Array; sign(bytes): Promise<Uint8Array /*64*/>}
    device/sign.ts               signing strings, base64url, P1363 length checks                    [100%]
    signaling/transport.ts       Transport {open(url, protocol): Promise<Socket>}; Socket {send, close, onMessage, onClose}
    signaling/client.ts          hello → sign → connect; acks; ping watchdog (60 s); reconnect 1 s → 30 s with jitter,
                                 reset after 30 s healthy; resume; 4410 → onSignedOut (wipe); 4401 → retry with backoff
                                 for 60 s, then "not recognized" (never a wipe); 4409 → stop
    call/machine.ts              pure step(call, event) → {call, effects[]}                         [100%]
    call/engine.ts               CallingEngine: one per device, up to 3 calls, call waiting, attended transfer
    media/adapter.ts             MediaAdapter / Peer / PeerFactory / Clock interfaces
    emergency/numbers.ts, emergency/route.ts                                                       [100%]
  src/web/                       DOM (tsconfig.web.json); reused by Electron (A2)
    webcrypto.ts                 Signer + key generation over crypto.subtle (non-extractable)
    idbKeyStore.ts               KeyStore over IndexedDB (injectable IDBFactory)
    browserMedia.ts              MediaAdapter over RTCPeerConnection, getUserMedia, RTCDTMFSender
    wsTransport.ts               Transport over WebSocket
  test/                          FakeTransport, FakeGateway (scripted), FakePeer, FakeClock, MemoryKeyStore
                                 (non-test modules, so they are type-checked); contract, machine table, client,
                                 engine, route table and generated tests, e2e.gateway.test.ts (against vox-gateway-testbed);
                                 type-checked by tsconfig.core.json (no DOM)
  test/web/                      tests that need the DOM: webcrypto (real, in Node), idb (fake-indexeddb); tsconfig.web.json
```

### 11.2 Interfaces (platform-neutral)

```ts
export interface Peer {
  createOffer(o?: { iceRestart?: boolean }): Promise<string>; createAnswer(): Promise<string>;
  setRemote(type: 'offer' | 'answer', sdp: string): Promise<void>;
  gathered(maxMs: number): Promise<string>;           // local SDP after bounded gathering (Guard's gathered())
  setDirection(d: 'sendrecv' | 'sendonly'): void;     // hold
  setMuted(m: boolean): void;
  insertDTMF(digits: string): boolean;                // RFC 4733; false → the engine sends the `dtmf` message
  onState(cb: (s: 'new' | 'checking' | 'connected' | 'disconnected' | 'failed' | 'closed') => void): void;
  candidateTypes(): Promise<string>;                  // "host=1 srflx=1 relay=0": types only, never addresses
  close(): void
}
export interface PeerFactory { create(iceServers: IceServer[]): Peer }
export interface MediaAdapter { microphone(): Promise<'granted' | 'denied' | 'prompt'>; peers: PeerFactory }
export interface Clock { now(): number; setTimeout(f: () => void, ms: number): unknown; clearTimeout(h: unknown): void; random(): number }
```

`react-native-webrtc` (A3) and Electron (A2) implement the same interfaces.

### 11.3 Call state machine

**States:** `dialing`, `ringing_out`, `early`, `ringing_in`, `answering`, `active`, `holding`, `held`, `resuming`, `transferring`, `parking`, `ending`, `ended(reason)`.

**Events:**

| Kind | Events |
|---|---|
| User | dial, answer, decline, hangup, hold, resume, mute, dtmf, transfer, attend, park |
| Gateway | ack_ok, ack_error, progress, answered, ring, cancel, bye, reoffer, transfer_progress, session_lost, session_resumed, signed_out |
| Media | offer_ready, answer_ready, ice_connected, ice_failed |
| Timers | ack_timeout, resume_timeout |

**Effects:** send, peer operations, ringtone start and stop, timers, UI notices.

**Tests:** a `TRANSITIONS` table lists every (state, event) pair that does something, and a test enumerates **every** pair: unlisted pairs leave the state unchanged with no effects.

**Properties:**
- `ended` never transitions again;
- no effect ever names a call the machine does not own;
- `signed_out` from any state ends every call and requests the wipe, except an emergency call, which ends only on `bye`.

**Engine rules:**
- answering a second call holds the first;
- attended transfer needs two calls on this device;
- mute is local;
- on `ice_failed` during an active call, the engine sends a `reoffer` with an ICE restart, and the call ends clearly if that fails.

### 11.4 `route()` (ARCHITECTURE §18a part 4, layer 1; pure, synchronous, 100% branch)

```ts
type Platform = 'ios' | 'android' | 'desktop' | 'browser'
type Cellular = 'in_service' | 'emergency_only' | 'out_of_service' | 'radio_off'
interface DeviceState { platform: Platform; hasPhoneRadio: boolean; cellular: Cellular; airplaneMode: boolean;
                        sim: 'absent' | 'locked' | 'ready' | 'network_locked'; osSaysEmergency?: boolean }
interface RouteConfig { emergency: readonly string[] /* 911 always added */; outsidePrefixes: readonly string[]; testNumber?: string }
type Route = { action: 'handoff' | 'voip911' | 'voip' | 'refuse'; kind: 'emergency' | 'test_933' | 'test_number' | 'ordinary'; number: string; reason: string }
export function route(dialed: string, device: DeviceState, config: RouteConfig): Route
```

**Rules:**
1. Remove spaces and `-().`. Keep digits, `*`, `#` and a leading `+`.
2. A leading `*` or `#` makes the number a feature code, routed `voip`. So `*911` is not an emergency number.
3. Strip one outside-line prefix when the remainder is an emergency number (`9911` and `9-911` become 911 where 9 is a prefix). 911 itself is never shortened.
4. Emergency means: in `config.emergency`, or 911, or `osSaysEmergency` (which can add numbers, never remove one). 933 is `test_933`; `testNumber` (test builds only) is `test_number`. Both follow 911's path.
5. For those kinds: on iOS or Android with a phone radio, and `cellular` of `in_service` or `emergency_only`, or on Android in airplane mode, the action is `handoff`. Otherwise it is `voip911`. The SIM state never blocks a handoff.
6. `refuse` only for empty or invalid non-emergency input. Never for the emergency kinds.

**Tests:**
- a hand table (number forms × states × platforms);
- `route.generated.test.ts`: the full cross product of the enums × about 40 number forms, plus 10,000 seeded random strings. Whatever normalizes to an emergency or 933 number is `handoff` or `voip911`, never `refuse` or `voip`;
- a test that `route` is not an AsyncFunction and never returns a Promise.

In A1 the browser always gets `voip911`, which goes through the gateway to FreeSWITCH's locked emergency route with the site's address. Production use waits for Connor (§17, item 9).

### 11.5 Presence (P11)

`presence_watch` and `presence_unwatch`, an `onPresence` callback, and the parked list for the pickup picker.

*Built (P11, 2026-12-12):* `PresenceWatcher` (`src/core/presence/watch.ts`), beside the engine on the same client; the callback is
`on({presence})`. P11 "Built" says how it behaves. P6c added the status `stale`: from a gateway that announces `presence_stale` the watch
asks to be told, and `presence {stale: true}` keeps the states as the last known until `stale: false` (P6's notes, "P6c").

### 11.6 Built (P7, 2026-12-11; review fixes 2026-12-12): where it differs from 11.1–11.4

[packages/calling/README.md](../packages/calling/README.md) shows how the pieces fit. What the build settled or changed:

- **The e2e test is `test/web/e2e.gateway.test.ts`**, not `test/e2e.gateway.test.ts`: it uses the browser's WebSocket (a DOM type), so it
  belongs with the DOM tests. `vitest.testbed.ts` (a vitest globalSetup) starts the testbed and passes its address to the test. **What P6's
  `cmd/vox-gateway-testbed` must do:** take `-device <device_id>=<SPKI base64url>` (the contract's TEST-ONLY device key, which the testbed
  must accept even if a real gateway refuses it), register that device on one line, listen with TLS on 127.0.0.1, and once it accepts
  connects print one stdout line `VOX_TESTBED {"url": "wss://127.0.0.1:<port>/v1/device", "ca": "<PEM path>", "answer": "<a number fakefs
  answers>"}` (`ca` optional, `answer` defaulting to 9196; P6b adds `refuse`, a number fakefs reports a transfer to as refused); SIGTERM
  stops it. The test connects, dials `answer`, waits for `active`, hangs
  up and expects `hung_up`. `make test-calling` builds the binary into `packages/calling/.testbed/` once `gateway/cmd/vox-gateway-testbed`
  exists (`$VOX_GATEWAY_TESTBED` overrides the path). Until then the test is skipped, and test-all prints why.
- **`Peer.setRemote` also takes `pranswer`.** Early media (a 183's SDP) is set as a provisional answer and the 200's SDP as the answer,
  because WebRTC takes a second remote description after a pranswer, never after an answer.
- **`Peer.createOffer` also takes `microphone: false`** (`OfferOptions`): the peer offers to receive audio only and never asks for the
  microphone again (it holds as `inactive`). An emergency call uses it when the microphone is refused, missing or busy. A3's peers implement
  it too. The browser's peer stops every track of a microphone granted after its call ended (the desk phone answered while the browser's
  prompt was up), so the microphone is never left captured.
- **The machine:**
  - `dial()`, `pickup()` and `ring()` make calls. The `dial` and `ring` events do nothing to a call that exists (a repeated ring).
  - One more media event, `media_failed {what}`: a peer operation failed, such as a refused microphone. The call fails before it is
    answered: the outgoing call ends, and the incoming one is declined `busy` on this device, so the desk phone keeps ringing.
  - `session_resumed` carries the gateway's state for the call from `ready.calls`, or `none`. With `none`, an outgoing call whose setup was
    never acked is sent again, and any other ordinary call ends as `lost`. An ordinary setup call the gateway says is already `active`
    missed its `answered`, and with it the SDP, so it ends with `bye {failed}` rather than stay silent.
  - **Emergency calls end only on `bye`, the user's hangup or a media failure** (D15). Nothing the session does ends one:
    - a sign-out, a lost session or the 30 s grace (their media may still flow);
    - a new session that no longer holds an answered one (the gateway restarted, §10.9): the call stays up, orphaned (notice
      `control_lost`, `CallView.controlLost`), is not listed in `resume` again, and a hangup ends it on the device alone. One still being
      set up is dialed again with its offer;
    - a missed `answered`: the call takes early media's SDP as its answer (FreeSWITCH's 183 and 200 carry the same SDP), or else re-offers
      with an ICE restart, whose ack carries a fresh answer. A gateway without `hold` refuses that re-offer, and then the call ends with
      `media_failed`: without an answer there is no audio either way, and a PSAP calls an abandoned call back;
    - a refused, missing or busy microphone: the call is offered again without it, once (notice `no_microphone`, `CallView.noMicrophone`).
      The PSAP still gets the call-back number and the site's address, and the caller hears the PSAP.
  - An emergency call waiting for a session says so at once (`emergency_waiting`) and again after 10 s (`emergency_no_line`, "call 911 from
    another phone"), and still goes if a session comes. One never sent (`offline`) hangs up at once, owing the gateway nothing.
  - **An emergency call's bye or cancel is owed across a lost session**, because §10.4 keeps the call at the gateway until it hears one: the
    call stays `ending`, is listed in `resume`, and the next session that holds it hears the bye again; a session that does not hold it ends
    it. Once the client stops for good the bye is given up.
  - **A park's ack after its `bye {transferred}`** (branch `a1/park`, 2026-12-12, the §12.7 finding): the call waits in `ending` (media
    stopped, `pending: park`) and ends as `parked` with the ack's slot and the `parked` notice. A failed or missing ack, a lost session or
    another `bye` ends it as parked with slot `null`. The gateway tells FreeSWITCH's bye at once and the slot in the ack after it (§10.6 as
    built), so this is the usual order.
  - **A hangup while the park is out** (review, 2026-12-12) waits the same way, with no bye: told `transferred`, then the ack, the call
    ends as parked with its slot. An ack with no bye yet gives the slot and sends the bye (in case FreeSWITCH has not hung up the leg),
    and the call ends as parked once that is acked; a failed or missing answer sends the bye, and the call ends as hung up. Before, the
    bye went at once and the slot was dropped though the caller was in the lot (a desk phone's "park, then hang up").
  - **A park acked whose bye went with a lost session** ends as `parked` when the new session no longer holds the call (before, it ended
    as `lost`).
  - **Transfer and park are refused for an emergency call** (`not_allowed`, nothing sent), and `attend()` with an emergency call as the
    other call too (review, 2026-12-12; D15). The web page already hid the buttons; the gateway refuses them as well (§10.6 as built).
  - **A transfer's ack is its result** (P6b, 2026-12-12; §10.6 as built): a failure takes the call back where it was, with
    `transfer_failed` carrying the gateway's error and status. A `transfer_progress {failed}` waits for that ack while it is due. A `bye`
    other than `transferred` while the result is awaited (the gateway tells it before the ack) ends the call for its reason with
    `transfer_failed {error: call_gone}`: the transfer failed and the call is gone. The web page says so in Recent calls (P6b review).
    After a `timeout` ack the call is `active` again; a `bye {transferred}` that comes later (the transfer went through after all, P6b
    review) ends it as transferred.
  - The table test also checks that every pair it lists does something for some event and call. The emergency property covers every new
    session state and `none`, and the refused microphone.
- **The signaling client keeps no queue.** A request with no session fails `offline`, and the machine decides: an ordinary call fails at
  once, and an emergency call waits and is sent by the next session's `session_resumed`. A message of a feature the gateway did not announce
  (`reoffer` needs `hold`, `pickup` needs `park`, and so on) fails `not_supported` without being sent. When the client stops (signed out,
  replaced, not recognized, stopped), a call still waiting fails as `line_unavailable` with a notice, except an emergency call while the
  client is only replaced or not recognized: the next `start()` still sends it. Every frame the device sends is checked by the contract's
  guard first, and an ack's waiter is registered before its frame is written. A key that cannot sign (or a connect the guard refuses) stops
  the client as `not_recognized`, never a wipe.
- **The engine** never puts an emergency call on hold for call waiting. 911 dialed (or hung up with its bye owed) on a client that is
  replaced by another tab, not recognized or never started starts it: the call takes the line back. `dial()` returns `offline` for 911
  only when the device is signed out or the app stopped the client, and the UI must then say to use another phone. ICE failure on a gateway
  without `hold` ends the call with `media_failed` (`ice`) rather than re-offer. On a sign-out the `wipe` event fires once no emergency call
  is left. History is this session's last 50 calls (D20).
- **What P5/P6's gateway must accept for this**, all within the contract: a `reoffer {purpose: ice_restart}` on a call it holds as
  `active` whose `answered` the device missed; a `call` sent again with the same `call_id` after `ready.calls` left it out; and a `bye` (or
  `cancel`) for an emergency call sent again on a newer session that lists it in `resume`. Replaying `answered` after a resume is not needed.
- **IndexedDB:** after another tab (a newer build) upgrades the database, the store closes for it and every later request fails with
  `VersionError` until the page reloads; P10 should offer a reload then.
- **route():**
  - 911 is built in. `COMMON_EMERGENCY` is the list an app passes as `RouteConfig.emergency`: **911 only**, not ARCHITECTURE §18a's "911,
    112 and the other common ones" (see the open item below). `GSM_EMERGENCY_112` is exported for an app to add once validation allows it.
    `test/route.test.ts` reads the extension pattern, the reserved codes and the site prefixes from `api/app/document/model.py` and
    `validate.py` (vitest provides them as text) and fails if any extension vox-api accepts would route as an emergency call under the
    default list, with any outside-line prefix.
  - Normalizing drops every Unicode space (not only U+0020), every format character (zero-width space, direction marks and isolates, the
    soft hyphen), every dash (the hyphen, the non-breaking hyphen, en and em dashes, the minus sign), the full-width `().` and a leading
    `tel:`, and reads decimal digits in any script (full-width, Arabic-Indic), so no common form of an emergency number is refused.
  - A leading `+` does not hide an emergency number (`+911`).
  - `osSaysEmergency` adds only input that is a valid dialed number.
  - `voip911` dials **911** for every emergency number, because the locked emergency route the compiler writes matches 911 and 933 only
    (`compiler/classes.EMERGENCY`). `handoff` keeps the number as dialed (112 included), for the phone's dialer and network.
  - `route.generated.test.ts` reads every string with its own oracle, built from tokens that know what they stand for.
- **Resolved (2026-12-22): extension 112.** `validate.py` reserves N11 codes, 933 and 988 (and them after 8 or 9), but not 112, so 112, 8112 and
  9112 are valid extensions, and a desk phone rings them. `COMMON_EMERGENCY` stays 911 only (112 is still not in the configured list), and
  the rule is decided in `route()`, so the web page and the phone read the same code. The numbers an OS calls emergency numbers
  (`osSaysEmergency`, Android only; the browser has no such list) stay emergency numbers, with one exception: a number that is not 911 or
  933 and is **exactly** an extension the app knows from the signed-in user's own phone system (`RouteConfig.extensions`, the People
  list's presence states, see below; plain digits, no outside-line prefix stripped, no `+`, no feature code) is an ordinary call, `reason: 'extension'`.
  911 and 933 (and them after 8 or 9, and the configured list and the test number) are never read from the directory; 988 and the N11 codes
  are unaffected.
  - **What "the directory" is.** It is the gateway's **presence list**, the same one the People screen shows
    (`gateway/internal/presence/derive.go`): the extensions the gateway has seen registered or on a call (first digit 1 to 8, 2 to 5 digits),
    kept as offline afterwards within the session, and replaced whole by each full snapshot. An extension that is offline and has never been
    seen in this session is **not** in it, so dialing it still follows the OS rule (the dialer, or voip911): the safe direction. Because the
    list takes a first digit of 1 to 8 only, 999, 000 and 08 can never be in it (so they are never read as extensions); in practice the
    numbers this affects are 112, and 110, 118 and 119 where a SIM country's list has them.
  - **When it is known.** The hub watches presence for the whole app shell (`apps/mobile/src/AppShell.tsx`, `usePresenceWatch`), not just
    one screen, so the list is empty only until the first presence snapshot after the session opens. It is kept
    when the watch stops and emptied when the session closes. Until then (and for any extension offline and unseen) 112 goes to the phone's
    dialer, or over PhotonVox as 911 where there is no service. An extension deleted mid-session stays in the set until the next full
    snapshot (accepted: the call goes to the phone system as an ordinary extension and fails there; it never reaches the cellular network).
  - **A better source (follow-up).** A complete directory, every published user from vox-api's `/tenants/{id}/me/directory`, would be a better
    source than presence: it does not depend on who has registered lately. Not built; this is a follow-up.
  - **Telecom.** On Android the hub tells Telecom `number: 'extension'` for such a call (never the digits: the address is
    `sip:extension@photonvox.invalid`), with a display name: the colleague's name when the app has one (the presence list carries no name
    today), else `Extension 112`. The digits are fine in the name, not in the address. So Telecom is never handed digits it could take for an
    emergency dial. No screen text changes.
  (The gateway's §10.7 rule also counts 112 as emergency, but only to exempt the call from limits; it never changes the route.)
- **Also in the package:** SHA-256 in plain TypeScript for `key_sha256` (the core has no WebCrypto, and neither has React Native);
  `p1363FromDer` for A3's key stores that sign in DER, left-padding a short `r` or `s`; a `KeyMaker` interface beside `KeyStore` and
  `Signer`; a KeyStore contract test run on the memory store and on IndexedDB.
- **Coverage:** `src/core/emergency/**`, `call/machine.ts`, `protocol/guard.ts` and `device/sign.ts` are held to 100% lines, branches,
  functions and statements (each file of `emergency/`). The global threshold stays at 95; at build, statements were 100% and branches
  99.4% (99.5% after the review fixes).

---

## 12. The engine side (P8 and P9; run by the lead in L1)

### 12.1 The `apps` profile

**Files:** `engine/apps-profile.sql.tmpl`, rendered by `engine/staging/apps-profile.sh check|apply|verify|undo`. It runs as postgres over the staging key, in `engine/live/gate-1c.sh`'s style: "STOP unless" expectations, backups `*.bak-a1-<ts>`, an undo section.

**What it writes:** it **clones `internal`'s `v_sip_profile_settings`** into a new `v_sip_profiles` row named `apps`, with description `PhotonVox apps profile`, `sip_profile_hostname` = FreeSWITCH's hostname, and ids uuid5 from a fixed namespace. It then applies these overrides and removals and adds one `v_sip_profile_domains` row (`all`):

| Setting | Value | Why |
|---|---|---|
| `sip-ip` / `sip-port` | `127.0.0.1` / `5090` | Nothing off the host reaches it |
| `ws-binding` | `127.0.0.1:5091` (explicit address) | The gateway's only way in. `verify` checks it with `ss -ltn`. |
| `wss-binding`, `tls*` | removed | |
| `rtp-ip`, `ext-rtp-ip` | as `internal` | Media goes straight between the device and FreeSWITCH |
| `inbound-codec-prefs`, `outbound-codec-prefs` | `OPUS,G722,PCMU,PCMA` (literal, not `$${global_codec_prefs}`) | Opus first on the app leg only (SPIKES §2b) |
| `apply-candidate-acl` | `rfc1918.auto` on staging, `wan.auto` in production (a template variable) | SPIKES §2a |
| `apply-inbound-acl`, `apply-register-acl`, `apply-proxy-acl`, `apply-nat-acl` | **removed; `verify` refuses them** | No ACL may skip digest here (the SPIKES §1c providers trap) |
| `auth-calls` | `true`; `accept-blind-reg` and `accept-blind-auth` `false`; `inbound-reg-force-matching-username` `true` | Calls run as the extension, so `toll_allow`, call classes, the block route and 911 apply |
| `multiple-registrations` | `contact` | One registration per device |
| `dtmf-type` / `rfc2833-pt` | `rfc2833` / `101` | PhotonEntry's `#` |
| `liberal-dtmf` | `true` | The Android app has no `RTCDTMFSender`, so its digits reach FreeSWITCH as the gateway's SIP INFO; without this FreeSWITCH drops them (found on a Pixel 8 Pro, 2026-12-20). The SDP is unchanged: RFC 4733 from browsers still works |
| `confirm-blind-transfer` | `true` (P6c, 2026-12-12; `verify` refuses rows without it) | FreeSWITCH reports a blind transfer's real outcome (its target answered, or the dial plan refused it), not 200 before the dial plan runs (§12.8 item 19) |
| `enable-chat` | `false` (2026-12-22; `verify` refuses rows without it) | SIP text messages off, as on every profile of the engine (GHSA-mg63-h38w-8p9p, `docs/ENGINE-CHAT-OFF.md`). FreeSWITCH's default is on |

**`check`** prints the rendered settings as a diff against `internal`, for review. **`apply`:**
1. Delete `/var/cache/fusionpbx/<hostname>.configuration.sofia.conf`.
2. Run `fs_cli -x 'sofia profile apps start'`.
3. Verify: `sofia status profile apps` shows RUNNING and WS on 127.0.0.1:5091; `internal`'s registrations and the demo's calls are unchanged.

If `start` fails, the script stops and prints the FreeSWITCH restart that would be needed. That restart happens only in a window Connor has OK'd. Never `sofia profile … restart`.

**As built (P9a, 2026-12-12):**
- **Rendered on the runner from what the engine holds.** `apps-profile.sh` reads internal's enabled settings in one query (password-like
  values masked), and `engine/apps_profile.py` writes them as literal rows into the template. `check` saves the SQL in
  `engine/staging/.state/apps-profile.sql` for review. Production (P12, GATE A1a) renders the same template with `--target production`:
  only the candidate ACL differs (`wan.auto`).
- **What the clone leaves out:** every `apply-*` setting, not only the four in the table (the overrides set `apply-candidate-acl` again),
  `ws-binding`, `wss-binding`, `tls` and every `tls-*`, and mod_sofia's other listener settings: `alias` (another SIP listener at its
  URL) and `bind-params` (appended to the bind URL). FusionPBX ships both disabled, so they matter only for a hand-tuned internal such as
  CT 600's; `verify` refuses them, enabled or not. Only enabled settings are copied. A setting whose name looks secret (`pass`,
  `secret`, `key`) and is not left out stops the render. On staging that gives 57 settings: 44 as internal, 13 from the table (58 and 14
  since P6c added `confirm-blind-transfer`).
- **The transaction stops unless** internal is the one enabled profile for the host, and its settings are unchanged since the read (an md5
  that PostgreSQL computes in the read and again in the write). It also stops if an `apps` profile exists, if another enabled profile
  uses 5090 or 5091 (any setting ending in `port` with that value, or any value ending in `:5090` or `:5091`; the render refuses it
  first), or if `photonvox-local` exists and is not one access control with default deny holding no node or exactly the node it writes
  (the default is checked on its own, so a list with no node and default allow stops it too). The rendered SQL never names a setting the
  profile must not hold. It checks what it wrote before the commit. The ids
  are uuid5s from a fixed namespace.
- **The event guard's allow (SPIKES §2e) is in the same transaction:** access control `photonvox-local`, default deny, one allow node
  127.0.0.1/32. The event guard reads allow nodes from the database on every failure, so nothing restarts. No profile may apply the list:
  `verify` and `staging-check.sh` fail when any profile setting or global setting names it. `undo` removes it only after the profile has
  stopped.
- **`apply`** clears `/var/cache/fusionpbx/<FreeSWITCH's hostname>.configuration.sofia.conf`, then runs `reloadxml` and
  `sofia profile apps start` (which reloads the XML itself too). It waits up to `WAIT` seconds (default 20) for RUNNING.
  - If the profile does not come up, it stops and names `apply --restart`. With `--restart` it runs `systemctl restart freeswitch`, and
    only after a failed start.
  - It never restarts a profile and never touches internal.
  - A rerun writes nothing when the rows are already as rendered, so `apply --restart` after a failed `apply` is the restart path.
  - "As rendered" means all of it: the settings (none disabled), one enabled profile row with FreeSWITCH's hostname (otherwise
    `sofia.conf.lua` leaves the profile out, and neither a start nor a restart brings it up), its one domain row, and `photonvox-local`
    exactly as written. Anything else stops `apply`, with each difference named, before anything starts: `undo` first. `check` names the
    differences too.
  - Just before `sofia profile apps start`, and so before any `--restart`, the rows are read again and must pass `verify`'s database
    checks (which also fail when a profile applies `photonvox-local`). A FAIL stops it with nothing started or restarted.
  - The read answer is backed up first, in `/root/photonvox-a1/apps-profile.bak-a1-<ts>.json` on the engine.
- **`verify`** checks the rows, then FreeSWITCH: RUNNING, URL 127.0.0.1:5090, `WS-BIND-URL` 127.0.0.1:5091, no (or empty) `WSS-BIND-URL`,
  `TLS-URL` and `TLS-BIND-URL`, Opus first in `CODECS IN` and `CODECS OUT`, internal running, and (`ss`) every socket on 5090 and 5091 on 127.0.0.1.
  `apply` also fails if the engine's registration count fell, and prints the calls before and after.
- **For L1 (§12.8 item 1):** a client on 127.0.0.1 is outside `localnet.auto`, so FreeSWITCH's SDP to the gateway carries `ext-rtp-ip`,
  which is cloned from internal. On CT 600 that is the public address, which remote devices need. On staging, `check` prints what internal
  advertises.

### 12.2 `engine/staging/webrtc.sh check|apply|restore-spike`

- `apply` scripts what spike 2a did by hand: `mod_opus` loaded and persisted (the `v_modules` row and `modules.conf.xml`, with backups), idempotent. `global_codec_prefs` stays as it is: the `apps` profile has its own lists.
- `restore-spike`, after L2:
  - puts `internal`'s `apply-candidate-acl` back (`rescan`, no restart);
  - removes `spike.vox.test` and extensions 9001–9010;
  - marks `wss-binding 7443` for removal at the next FreeSWITCH restart window.

**As built (P9a, 2026-12-12):**
- **`restore-spike` keeps `spike.vox.test`** (a deviation). The domain is the write-path spike's reference (ENGINE.md, SPIKES §1), and
  `prove-publish.sh` counts its dial plans.
- **It removes extensions 9001–9010 as FusionPBX's own extension delete does** (`extension.php` `delete()`, `voicemail.php`
  `voicemail_delete()`), in one transaction:
  - their extension users, extension settings, follow me and its destinations, and the domain's ring group destinations to 9001–9010;
  - voicemail boxes 9001–9010 with their options, messages, destinations (also another box's copy to them) and greetings.
  - Call records (`v_xml_cdr`, `v_xml_cdr_extensions`, …) and call blocks stay, as FusionPBX leaves them, so the spike's calls stay in
    the history. The boxes' files on disk stay too.
- **Every row it changes or deletes is backed up first**, in one read, in `/root/photonvox-a1/webrtc-restore-spike.bak-a1-<ts>.json`.
  SIP passwords, voicemail PINs and the values of extension settings whose names look secret are left out. The tables are FusionPBX
  5.5's: a missing one stops the script at that read, before anything changes.
- **The candidate ACL is set to `none`, rescanned, then deleted.** A rescan only appends the candidate lists it reads; in mod_sofia's
  parser only the value `none` empties them. Deleting the row and rescanning would therefore leave `rfc1918.auto` live. The script clears
  the cache before the rescan, and the deleted row is FusionPBX's stock.
- **`wss-binding` is switched off in the database**, as FusionPBX ships it. The cache is cleared and nothing is rescanned. The change is
  listed in `/root/photonvox-a1/next-restart.txt` on the engine, and port 7443 closes at the next FreeSWITCH restart.
- **`apply`:** enables the `v_modules` row (inserting it if missing), puts the load line before `</modules>` (a commented line is left
  alone), runs `load mod_opus` if needed, and checks that `show codec` lists OPUS. Backups are `*.bak-a1-<ts>`, and
  `/root/photonvox-a1/webrtc-<command>.bak-a1-<ts>.json` for rows.

### 12.3 coturn

**Install:** `engine/coturn/install.sh <user@host> <ssh key> <listen ip> <media ip> [--test-cert]`:
- `apt-get install --no-install-recommends coturn`, then `apt-mark hold coturn`;
- the secret is made on the runner in `~/.config/photonvox/turn-<host>.secret` (0600) and piped over ssh into the config (`root:turnserver` 0640) and the gateway's `turn-secret` credential. It is never printed.

**`engine/coturn/turnserver.conf.tmpl`:**
- `use-auth-secret`, `static-auth-secret`, `realm`;
- `listening-ip` and `relay-ip` set to the engine;
- ports 3478 (UDP and TCP) and 5349 (TLS; self-signed on staging);
- `min-port`/`max-port` outside FreeSWITCH's RTP range (from L0);
- `no-multicast-peers`, `no-cli`, `no-tlsv1`, `no-tlsv1_1`, `fingerprint`;
- `user-quota`, `total-quota`;
- **`denied-peer-ip=0.0.0.0-255.255.255.255`** and `::-ffff:…`, with **`allowed-peer-ip=<FreeSWITCH media address>`** only, so coturn is never a relay into 10.10.0.0/16.

On staging it replaces the LXC 800 spike container `vox-spike-a0-turn`, which is removed after L2 (SPIKES §2c).

**As built (P9a, 2026-12-12):**
- **The package never runs its stock configuration**, which relays for anyone. A temporary `/usr/sbin/policy-rc.d` (`exit 101`) holds back
  the package's own start during `apt-get install --no-install-recommends -o Dpkg::Options::=--force-confold`. The script stops if a
  policy-rc.d is already there. The unit stays disabled until the configuration is written, so a reboot in between cannot start it. Then
  `apt-mark hold coturn`.
- **Relay ports 49152–49407**, checked on the engine against `switch.conf.xml`'s RTP range (16384–32768 when unset).
- **The relay reaches FreeSWITCH's RTP range only.** coturn 4.6.1 checks a peer's address and never its port (`good_peer_addr()`), so
  `allowed-peer-ip=<media ip>` alone would let anyone holding TURN credentials (any paired device) send UDP to every port on that
  address. Relayed packets come from the engine's own address over `lo`, which FusionPBX's rules accept before their policy DROP and
  after the event guard's chains: snmpd (FusionPBX's installer gives it community `public` on every address) would answer, and SIP
  REGISTERs with wrong passwords would get the engine's own address blocked. So `install.sh` checks first, and installs and starts
  nothing unless a line commented `photonvox-a1-turn-relay` is live and in rules.v4 ahead of `-i lo -j ACCEPT`: UDP over `lo` to the
  media address from the relay ports, to any port outside the RTP range, is dropped (§12.6). `no-tcp-relay` keeps the relay to UDP,
  which that line covers.
- **The secret** is the first line of ssh's input. It is written as `static-auth-secret` and as
  `/etc/vox-gateway/credentials/turn-secret` (0600, in a 0700 folder). **P9b:** `gateway/install.sh` must keep that file, or write it from
  the same runner file.
- **Added to the list above:** `relay-ip`, `no-tcp-relay`, `no-software-attribute`, `no-rfc5780`, `no-stun-backward-compatibility`,
  `response-origin-only-with-rfc5780`, `stale-nonce=600` and `syslog`. Quotas are 12 per credential and 1200 in all; the realm is `photonvox`.
- **`--print-config <listen ip> <media ip>`** prints the configuration without the secret, for review.
- **The certificate:** `--test-cert` makes a self-signed P-256 certificate for the listen address when `/etc/coturn/tls/turn.crt` is
  missing. Without the flag, the script stops unless a certificate is there.
- **For L1 and L2:** Debian 12's coturn is 4.6.1, and the option names are 4.6's. Whether coturn accepts its own host as the allowed peer
  (relay-ip equals the media address) is §12.8 item 14's question, with the relay drop line proven there too.

### 12.4 vox-agent (P8)

- **Second secret:** `Config` reads optional `VOX_AGENT_GATEWAY_SECRET` (32 or more characters) and `VOX_AGENT_GATEWAY_OPERATIONS` (default `live`; any other value refuses to start).
  - `verify` tries the main secret first, then the gateway secret.
  - A request signed with the gateway secret may call only those operations.
  - `_domain()` scoping is unchanged.
- **`live`** gains `parked: [{slot, since}]` from `valet_info`, filtered to the domain's lot. The format is confirmed in L0.
- **Reaching the agent:** the gateway reaches the agent on the engine's own address. Traffic to one's own address goes over `lo`, which FusionPBX's rules accept; the agent already reaches ESL on 127.0.0.1. L0 confirms the `-i lo` accept.
- **Install:** on staging, `agent/install.sh` gains the two lines. On CT 600 this is GATE A1a.

**As built (P8, 2026-12-11; agent 0.2.0, installed nowhere):**
- **Second secret:**
  - A gateway secret equal to the main one also refuses to start. Otherwise a request signed with it would pass as the API's.
  - The gateway's operations are `VOX_AGENT_GATEWAY_OPERATIONS` ∩ `VOX_AGENT_OPERATIONS`. An engine that does not allow `live` refuses it to both clients; the agent still starts.
  - Every other operation signed with the gateway secret gets 404 "no such operation", as a disallowed operation does today. Nothing reaches FreeSWITCH.
  - Both secrets share one replay set. `vox_agent.client()` names the signer (`api`, `gateway` or none), and `verify()` is unchanged, so P3's port of it still holds.
  - The agent's log line for a gateway request ends in `client=gateway`.
- **`parked`:**
  - It reads `valet_info park@<domain>` and keeps only `<lot name="park@<domain>">` (compared case-insensitively, as `valet_info` does). Each `<extension uuid="…">` is one parked call.
  - Each entry is `{slot, lot_key, since}`. `lot_key` is the lot's own key for the call, exactly as printed (`*5901` or `5901`). `slot` is that key with a leading `*` removed: digits only.
  - L0 found the lot empty, so the form 5.5.12 uses is still open (§12.8 item 10). A direct park is held as `valet_park park@<domain> *<slot>` (SPIKES §2e), but valet's `auto in 5901 5999` (the `*5900` auto slot) may key plain digits. Both forms can then sit in one lot, so both are listed, and **two entries may share a `slot`**. P6 builds the pickup from `lot_key` and must not treat `slot` as unique until L1 settles the form. If the form is `01`, P6's `PICKUP_TEMPLATE` is `*59{slot}`.
  - Positions that are not digits are left out. At most 100 are read.
  - `valet_info` prints no time, so `since` (unix seconds) is the parked channel's last transfer, from `uuid_getvar <uuid> transfer_source` (`<unix>:<uuid>:bl_xfer:<destination>/…`). A park is a transfer into the lot, from a phone's park key or from the gateway's REFER. Without that variable, `since` is the channel's `created_epoch` from the channel list `live` already reads, else `null`.
  - A channel id that is not a UUID is never put in a command. A `parked` entry carries no channel id or address; since agent 0.6.0 (2026-12-20 parked_party) it carries `number` and `name`, who is parked (the leg's caller ID, or its callee for an outbound leg), which the same channel's `cid_num` already shows in `channels`. The parked call's channel is still listed in `live`'s `channels` with its id and numbers, as every channel in the domain is.
  - If `valet_info` is missing or not XML, `parked` is `[]`.
  - `live` runs all its commands, one `uuid_getvar` per parked call among them, over **one** event socket connection. A full lot therefore costs 99 more commands, not 99 more connections (the gateway polls `live` every few seconds while presence is watched). L3 still measures `live`'s time with a busy lot, not only with an empty one.
  - **What the gateway must convert (P6, P11):** the agent reports the engine's facts, and `contract/calling/v1` is stricter. P1's draft (branch a1/p1, not merged when this was written) has `slot` `^[0-9]{1,4}$` and `parked_call.since` as a required RFC 3339 timestamp. vox-gateway therefore turns `since` (unix seconds) into RFC 3339 and puts its own first-seen time in place of a `null` `since`. It drops any entry whose `slot` fails the contract's pattern.
- **`agent/install.sh --gateway`** makes `~/.config/photonvox/agent-gateway-<host>.secret` on the runner (0600) once and never prints it. It writes `VOX_AGENT_GATEWAY_SECRET` and `VOX_AGENT_GATEWAY_OPERATIONS=live` into the engine's file, replacing earlier copies of the two lines and keeping every other line. The secret travels on ssh's input, not on a command line. `--gateway-off` removes the two lines.
  - P9's `gateway/install.sh` gives the gateway the same runner file as its `agent-secret` credential.
  - An update without either option leaves the two lines as they are.
  - **Checks before anything is touched.** An agent restarted with a secret it refuses stays down until someone fixes the file by hand; on CT 600 that would take `live` and the checks away from production. So the runner's file is checked first, with the agent's own `Config`: it must be one line of 32 or more letters, digits, `-` or `_`, and must differ from the runner's copy of the main secret. An empty or short file is refused (exit 2). An empty file would otherwise write an empty line, which quietly turns the gateway off. The engine then compares it with its own `VOX_AGENT_SECRET`, reading it from the connection's input, and refuses a match. This happens before any line is written, including an operations list given on the same run. A runner secret file (the main one too) is written under another name and moved, so a run cut short never leaves it empty.
  - **The operations warning.** If the engine's `VOX_AGENT_OPERATIONS` (its last such line, as systemd reads it) leaves out `live`, the installer still sets the lines. It then warns that the gateway is refused everything until `live` is added, instead of saying "it may read live only".
- **Version:** `VERSION` is `0.2.0`, and the new `agent/CHANGES` records it (STEP5-PLAN: agent versions are raised in merge order). Step 5's WP3 also plans a 0.2.0, so whichever of the two merges second takes 0.3.0.
- **Answer shape:** `live` keeps every field it had and only adds `parked`. `api/app/engine/agent.py` documents the field and expects older agents to leave it out.
- **Presence's host (P11's review, agent 0.5.0, `agent/CHANGES`):** each `live` channel gains `presence_in_domain`, whether its presence_id's host is the domain asked for (compared without case); the host itself is never sent. With manage-presence on, FreeSWITCH gives an inbound leg with no presence_id `<From user>@<From host>`, so a carrier's leg on a profile of its own (CT 600's `htc`, `gateway: false`) with a short caller ID otherwise named a colleague's extension in the gateway's presence. vox-api reads nothing new.

### 12.5 vox-gateway install

**`gateway/install.sh <user@host> <ssh key> [--admin ip:port] [--public ip:port] [--when-idle[=10m]|--now] [--rollback]`**, copying `agent/install.sh`'s rules:
- validates its arguments locally first;
- on a first install, makes the secrets on the runner (`~/.config/photonvox/gateway-<host>.secret`, 0600) and pipes them into `/etc/vox-gateway/credentials/`;
- makes a self-signed certificate when asked (`openssl`, SAN = the IP), and prints its public SPKI pin, which is not a secret, for the harness;
- on an update, keeps `/etc/vox-gateway.env` and the credentials and changes only the lines named (VOX-B-7);
- copies the binary to `/opt/vox-gateway/vox-gateway.new` and compares the **sha256 on both sides**;
- `--when-idle` waits for `calls.active == 0` in `/run/vox-gateway/status.json`;
- swaps `current` to `.prev` and `.new` to `current`, restarts, and ends with `systemctl is-active`;
- `--rollback` swaps `.prev` back the same way.

**`gateway/vox-gateway.service`:**
- `DynamicUser=yes`, `StateDirectory=vox-gateway`, `RuntimeDirectory=vox-gateway`, `LoadCredential=` for each file;
- `NoNewPrivileges`, an empty `CapabilityBoundingSet` and `AmbientCapabilities` (all ports above 1024);
- `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, `PrivateDevices`;
- `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX`, `RestrictSUIDSGID`;
- `MemoryMax=256M`, `LimitNOFILE=65536`;
- `TimeoutStopSec=360`, `KillMode=mixed`, `Restart=on-failure`;
- `After=freeswitch.service`.

**As built (P9b, 2026-12-12):**
- **Usage:** `gateway/install.sh <user@host> <ssh key> [--admin ip:port] [--public ip:port] [--env file] [--binary file] [--test-cert]
  [--when-idle[=10m]|--now]`, or `--rollback [--when-idle|--now]`. Three options beyond the plan's: `--env` (a first install's settings,
  default `engine/staging/vox-gateway.env`, §10.2's staging column with the dev stack's staging instance id), `--binary` (default
  `gateway/bin/vox-gateway`, where P6's `gateway/scripts/build.sh` writes) and `--test-cert` (the plan's "when asked"; L1 step 5 now gives
  it). Without `--now` it waits (`--when-idle=10m`).
- **Checked on the runner before the engine changes:** the arguments (`--admin` a private or loopback ip:port, `--public` the engine's,
  never a wildcard); the secret files (one line of 32 or more letters, digits, `-` or `_`); the settings, by the binary's own `-check` run
  on the runner over them with stand-in credentials and a throwaway certificate, so a misspelled or secret-holding setting never reaches
  the engine (its message names the setting, never a value). The only thing read from the engine first is which files are there.
- **Settings:** a first install writes the `--env` file, with `--admin` and `--public` replacing the listeners and `--public` the names
  devices dial. An update keeps the engine's file, changes only the lines named (said so, with a `.bak-a1-<ts>` of the old file), warns when
  the names no longer cover a new public listener, and refuses `--env` (VOX-B-7).
- **Credentials** (`/etc/vox-gateway/credentials`, root, 0700; each file 0600; each sent on ssh's input, never a command line, never
  printed); a file already there is kept:
  - `secret`: made once on the runner in `~/.config/photonvox/gateway-<host>.secret` (0600), the file `seed-a1` gives `manage set-gateway`.
    When the engine already has one, the engine compares the two by hash and says only whether they differ.
  - `agent-secret`: P8's runner file `agent-gateway-<host>.secret`; made here when `agent/install.sh --gateway` has not run yet (it then
    uses this one), so either may run first. Refused if it equals the agent's main secret (`agent-<host>.secret`). A difference from the
    engine's copy is reported.
  - `turn-secret`: coturn's (`engine/coturn/install.sh` writes it), kept; written from `turn-<host>.secret` only when missing, and without
    either the install stops: coturn first (§16's order).
  - `tls.crt`/`tls.key`: `--test-cert` makes a self-signed P-256 certificate on the engine for the public address (SAN IP, 825 days); the
    key never leaves the engine. Without the flag a pair must be there. Its **SPKI pin** (not a secret) is printed and kept in
    `~/.config/photonvox/gateway-<host>.pin`, where `device.mjs` finds it.
  - `previous-secret` (a rotation, by hand): loaded through a drop-in, `vox-gateway.service.d/previous-secret.conf`, written only while the
    file exists, because a `LoadCredential=` line naming a missing file would stop the unit from starting.
- **Then, in order:** the binary to `/opt/vox-gateway/vox-gateway.new` with its SHA-256 compared (a damaged copy is left aside) and its
  `-version` run; the unit beside it; the missing credentials; the settings as `vox-gateway.env.new`; then **`vox-gateway.new -check`** over
  them and the real credentials. Only when that passes: the wait (below), then the settings, `vox-gateway` to `vox-gateway.prev`, `.new` to
  `vox-gateway`, the unit to `/etc/systemd/system`, `daemon-reload`, `enable`, `reset-failed`, `restart`, `systemctl is-active`, and a check
  that the gateway listens on exactly its admin and public addresses (§10.2). A refused check leaves the running gateway untouched.
- **The same build again is not swapped** (review fix, 2026-12-12): when `.new` equals the running binary (a renewed certificate, a listener
  moved, L2 #16's re-run of what L1 installed), `vox-gateway.prev` is kept, so a rollback target is never lost to a re-run; the settings
  and the unit are still put in place and the gateway restarts.
- **The start limit is cleared before every restart** (review fix, 2026-12-12). The unit's limit (five starts in 300 s) counts manual
  starts too, and only `systemctl reset-failed` lifts it before the interval ends (systemd.unit(5)). Without it, after a build that passes
  `-check` but fails when it starts (a listener address the host lacks, a sandbox option the container refuses), the rollback's restart was
  refused too, after the swap, and a second `--rollback` put the failing build back. A failure now names the current binary and
  `vox-gateway.prev` (version and SHA-256), and after a failed rollback says not to run the toggle again. The fake systemd in
  `engine/tests/fake_engine.py` plays the limit, `reset-failed` and a build that fails at start.
- **`--when-idle`:** idle is a stopped gateway, or a heartbeat at most 30 s old with `calls.active` and `calls.setup` both 0. No readable
  heartbeat, or a stale one, while the unit is active counts as busy. On the time limit it stops with nothing swapped.
- **`--rollback`** runs `vox-gateway.prev -check` over the settings as they are, then swaps the two binaries (a second rollback returns),
  restarts and checks as above.
- **The unit** is §12.5's list plus: `Type=exec`, `RestartSec=5`, five failed starts in 300 s stop the retries, `StateDirectoryMode=0700`,
  `RuntimeDirectoryMode=0700`, `UMask=0077`, `TasksMax=512`, `Environment=GOMEMLIMIT=200MiB` (Go's heap target under `MemoryMax`),
  `DevicePolicy=closed`, `ProtectKernelLogs`, `ProtectClock`, `ProtectHostname`, `RestrictNamespaces`, `RestrictRealtime`,
  `LockPersonality`, `MemoryDenyWriteExecute`, `SystemCallArchitectures=native`, `SystemCallFilter=@system-service ~@privileged
  @resources` (EPERM). `TimeoutStopSec=360` is `VOX_GATEWAY_DRAIN_MAX` plus 60 s (a test holds them together). systemd 252 (the runner's
  and Debian 12's) verifies it with no warning; `systemd-analyze security --offline` rates its exposure 1.6. `ProtectProc` and `ProcSubset`
  are left out: they remount `/proc`, which an LXC container may refuse. **For L1:** the options beyond vox-agent's (listed in the unit's
  header) have not run on CT 610 yet; if one is refused there, `journalctl -u vox-gateway` names it, and a drop-in can turn it off.
- **Certificate renewal (P5's open item): a restart.** systemd copies `LoadCredential=` files when the unit starts, so the gateway's 60 s
  mtime reload never sees a renewed pair; a renewal is `install.sh … --when-idle` (the same binary is fine). Reading the pair from a path
  systemd does not copy would need a gateway setting for it (a P5 change), not made.

### 12.6 Firewall and staging check

**`engine/staging/a1-firewall.sh check|apply|undo`** inserts accept lines with `iptables -I` and persists them by sed after the L0 anchor in `/etc/iptables/rules.v4`. It makes a `.bak-a1-<ts>` first and runs `iptables-restore --test`. **Never `iptables-save`** (fail2ban chains).

| Port | From | Why |
|---|---|---|
| tcp 8782 | 10.10.0.80 only | dev vox-api to the gateway admin API |
| tcp 8443 | 10.10.0.80, and the runner's address from L0 | devices |
| udp/tcp 3478, tcp 5349, udp relay range | the same | TURN |

`apps` binds loopback, so it needs no rule. Connor's nftables guard is never touched.

**`scripts/staging-check.sh` gains checks that:**
- `apps` listens only on 127.0.0.1;
- 8782 does not answer from anything but 10.10.0.80;
- coturn denies every peer but the media address;
- no new public SIP has appeared.

**As built (P9a, 2026-12-12):**
- **`a1-firewall.sh` writes six lines** with comments `photonvox-a1-*`, in the form `iptables -S` prints:
  - tcp 8782 from 10.10.0.80;
  - tcp 8443, 3478 and 5349, and udp 3478, from 10.10.0.80 and from `RUNNER_IP` (default 10.10.0.11);
  - **the relay drop line** (`photonvox-a1-turn-relay`): `-d <MEDIA_IP>/32 -i lo -p udp --sport 49152:49407 ! --dport <RTP range> -j
    DROP`. It keeps coturn's relay to FreeSWITCH's RTP range (§12.3). `MEDIA_IP` defaults to the staging host's address, the relay ports
    are `install.sh`'s (a test holds them equal), and the RTP range is read from `switch.conf.xml` (the script stops if the two meet).
- **Where they go:** right after the last anchor (the mgmtnet line when present), both live and in rules.v4, so ahead of FusionPBX's
  `-i lo -j ACCEPT`; the script stops if the anchors come after it. For rules.v4, every A1 line is taken out and put back after the
  anchor. The file is written only when it differs, after a backup and `iptables-restore --test`.
- **Its own lines are found by their comment.** `apply` first takes out live `photonvox-a1-*` lines that are not among the six (an
  earlier `RUNNER_IP`'s, say), and moves any of the six that is live but out of place (before the anchors, or after the lo accept).
  `undo` takes out every live `photonvox-a1-*` line, whatever address it names, and refuses while coturn runs, since the relay drop line
  must stay as long as coturn does. `check` lists stale lines, live or saved, and where the relay drop line sits.
- **No relay-range accept (a deviation).** coturn's only peer is FreeSWITCH on the same host, which reaches the relay ports over `lo`. udp
  5349 (DTLS) is not opened either.
- **`staging-check.sh` also checks that:**
  - only FusionPBX's four profiles and `apps` run, and FreeSWITCH's off-loopback SIP ports are only 5060, 5080 and spike 2a's 7443;
  - 127.0.0.1 is in neither event-guard chain;
  - `photonvox-local` is applied by nothing, and allows 127.0.0.1 whenever the `apps` rows exist;
  - fail2ban bans 127.0.0.1 in no jail, and while the `apps` rows exist every jail ignores it (`ignoreself` or `ignoreip`);
  - every INPUT accept that could take TCP 8782 names 10.10.0.80/32, the runner gets no answer on 8782, and nothing listens on 8782 on
    every address;
  - coturn denies every IPv4 and IPv6 peer, allows `MEDIA_IP` alone and no loopback peer (`allow-loopback-peers`), and listens on
    `MEDIA_IP` only (default: the staging host);
  - coturn takes the shared secret's credentials alone: `use-auth-secret`, and no `no-auth`, `lt-cred-mech`, `oauth`, static `user=` or
    user database. Lines that hold no secret are read one by one; lines that can (`user=`, the `*userdb=` lines) are only counted on the
    engine, because the file holds the secret;
  - coturn relays UDP only (`no-tcp-relay`), and the relay drop line, built from coturn's own `min-port`/`max-port` and the RTP range, is
    live ahead of the lo accept and in rules.v4.
- **Its header lists every check**, and the one TCP connection it opens from the runner (to `<staging>:8782`, which must not answer).
- Each check passes while its piece is not installed.

### 12.7 Seed and harness

- **`api/scripts/dev_a1_seed.py`, run by `scripts/dev-stack.sh seed-a1`:**
  - organization "A1 test" on the dev stack's non-simulated staging instance, domain `a1.vox.test`;
  - users 201 Ada (desk phone and browser), 202 Bob (`ring: app`), 203 Cy (browser only), 204 Dee (`ring: desk`), and a DID to 201;
  - published with `manage publish`;
  - then `set-gateway`, with the secret on stdin from the runner file.
  - SIPp desk-phone passwords go to a 0600 file on the runner, as `scripts/demo-sim.sh` does, and are never printed.
  - **Never the demo domain, the HUEPC copy or `spike.vox.test`.**
- **`engine/staging/a1/`:** a Vite library page built from the **real** `@photonvox/calling` (core plus `src/web`), and a Playwright driver `device.mjs` using the `playwright-core` pinned to web/'s version and the cached Chromium (as `spikes/a0-webrtc` does).
  - Commands: `pair` (the code read from stdin), `call <to>`, `answer-next [delay]`, `hold`, `resume`, `transfer <to>`, `attend <to>`, `park`, `pickup <slot>`, `measure`.
  - Flags: `--use-fake-ui-for-media-stream`, `--use-fake-device-for-media-stream` with the spike's tone, and `--ignore-certificate-errors-spki-list=<pin>`.
- **`engine/staging/prove-apps.sh`:** modeled on `prove-publish.sh` with `lib.sh`. It runs `staging-check.sh` at the start and the end, and never dials 911, 933, 988 or N11.
- **`sipp/scenarios/phone-answer.xml`:** gains an answer-delay variable if it has none, so ring-together can be tested in both orders.

**As built (P9b, 2026-12-12):**
- **The seed** (`api/scripts/dev_a1_seed.py`, run by `scripts/dev-stack.sh seed-a1`):
  - **Order:** the staging instance's gateway set and proved first (`manage set-gateway`'s own code), because validation refuses `app` and
    `desk` on an engine without one (§9.6); then the document published (`manage publish`'s code), the links written, and the registry
    pushed (`gateway-push`'s code, so L1 step 7 needs no separate push). `seed-a1` therefore runs after `gateway/install.sh`.
  - **Beyond the plan's four users:** a second site, the annex, whose unreachable calls are hung up (`unreachable: none`), with **205 Eve
    (`ring: app`)**, for L2 #9's hang-up case; the ring group `front` (Ada, Bob, Dee) and the page **250** (Ada, Bob, Dee) for L2 #9 and #10;
    three fictional numbers: +1 212 555 0700 to Ada (the office's 911 call-back and caller ID, so no call-back reaches an app-only user),
    0701 to the group, 0702 the annex's (to Ada).
  - **People and links:** one person per user and an owner, "A1 Admin", each with direct access, every user linked to their own person
    (D7). `~/.config/photonvox/a1-subjects.json` (optional, `{"u-ada": "<dev Zitadel subject>", "admin": …}`) gives a person a PhotonID
    subject, so they can sign in to the dev web app (L2 #15); an existing person with that subject is used.
  - **Refused, before anything is written:** production; the demo organization (its id) or any organization marked demo; the demo's
    domain, `spike.vox.test` or a domain another organization holds; one of its three numbers held for another organization (review fix,
    2026-12-12, as `manage`'s demo seed refuses; Photon's stock, held for none, is taken); a phone system taken over in place (the HUEPC
    copy); a simulated instance; an instance named `staging` that is not the dev stack's.
  - **The desk phones' passwords** (201, 202, 204): the seed's `phones` mode, which `seed-a1` writes straight into
    `~/.config/photonvox/a1-phones.json` (0600, written whole then moved; never on the terminal). `prove-apps.sh` reads it as `lib.sh`'s
    `pw` reads. Every input travels on standard input ahead of the code, never on a command line.
- **The harness** (`engine/staging/a1/device.mjs`, the page `page/device.ts`):
  - The page is a Vite library build (`.build/`, git-ignored, rebuilt when a source is newer) of the real `@photonvox/calling`, core and
    `src/web`, with web/'s Vite, TypeScript and `playwright-core` (web/'s lockfile pins it; no new lockfile). Chromium is Playwright's cached
    build. Each device is a persistent Chromium profile in `~/.config/photonvox/a1-devices/<name>` (0700), so its key, made
    non-extractable and kept in IndexedDB, survives between runs.
  - The page is served by Playwright at `http://localhost:5183`: an origin in the gateway's `VOX_GATEWAY_ORIGINS`, a secure context
    (WebCrypto, IndexedDB), and loopback, so Chrome's Local Network Access lets it reach the gateway's private address.
  - `pair` signs the proof in the page and posts it from Node (a page at that origin would need CORS on vox-api). It takes a bare code or
    what `manage pairing-code` prints, and never prints it.
  - Commands: the plan's, where `attend <to>` makes the consultation call to `<to>` and then the attended transfer, plus `decline-next`,
    `no-ring`, `hangup`, `dtmf`, `wait`, `mark`, `wait-signed-out`, `start`, `stop`, `status`, `probe good|replay|other-key|wrong-host` (raw
    connects, L2 #12), `enroll <organization> <user>` (PhotonID's way in, `POST /tenants/{t}/me/devices`, a token for the line's linked
    person on standard input, never printed; added in the review for L2 #7's self route), `info`, `forget`, `events`, `selftest` and
    `build`. Commands joined by `then` share one session; `serve` reads them one
    a line, which `prove-apps.sh` uses to drive several devices at once. `--keep-key` keeps the key on a sign-out, so a reconnect shows the
    gateway's 4410 (L2 #7). `--relay=udp|tcp|tls` keeps only that TURN server and sets `iceTransportPolicy: relay` (L2 #11).
  - `no-ring <s>` is ok only when nothing rang **and** the session and the line were ready from start to end (sampled every 100 ms): a
    device that dropped is not rung either, and must not pass for one the gateway chose not to ring (review fix, 2026-12-12). `mark` sets the
    time `wait-signed-out` measures from (sent right before the API call).
  - `measure` reports what spike 2b's `device.mjs` did (the peak, the share audible) plus the dominant tones, silent gaps and, from
    `getStats`, the codec, packets, loss, jitter, DTLS and SRTP, and the selected path's candidate types and relay protocol. Never an
    address, SDP or a credential.
  - **The guard** (made broader in the review, 2026-12-12: `*67411` and `9*67411` passed, and the bash copy let full-width digits through):
    `call`, `transfer`, `attend` and `pickup` refuse anything but ASCII digits and `* # + - ( ) .` and space (full-width or other scripts'
    digits, invisible characters, letters), then any 8 digits or fewer that end in an N11, 933, 988 or 112, so with an outside-line prefix,
    a leading 1 or after a feature code (FusionPBX's `*67` transfers to what follows), before a browser starts. `dtmf` refuses digits that
    hold 911, 933 or 988. `prove-apps.sh`'s `safe` is the same rule, with its character lists spelled out so no locale changes it (a test
    holds the two equal over about 10,000 numbers, feature codes and non-ASCII ones included). The page also asks the package's `route()`
    before `dial()` and `transfer()`, and refuses what it calls an emergency, 933 or test number (`dial()` places such a call at once).
- **`prove-apps.sh`:** `m1` (L1 steps 8-10, printing what L1 records), `m2 [proof …]` (L2's table by number), `--list`. It runs
  `staging-check.sh` first (a failure stops it before any call) and in its exit trap, where a failure fails the run: every FAIL line is
  shown, counted, and the script exits 1 (review fix, 2026-12-12). It never leaves the dev API stopped (proof 8). Review fixes, 2026-12-12:
  - **L2 #7** measures from the API call. Each try is a new device for Cy, registered at the apps profile and on a call to the desk phone
    201; `mark` goes to the device right before the sign-out, and three times are taken from it: `signed_out`/4410 at the device, the
    device's contact (`pv-<id hex>`) gone from `sofia status profile apps reg`, and 201's BYE (the last two on the runner's clock by polling
    over ssh, so upper bounds). Each p95 must be under 5 s. Routes, in turn: self (`DELETE /me/devices/{id}`, with `A1_SELF_TOKEN`, a dev
    Zitadel token for Cy's person: `a1-subjects.json`'s `u-cy`; those tries' devices are enrolled with it, since a device paired by code
    belongs to no person and `/me/devices` cannot reach it; vox-api takes 20 enrollments an hour a person) and admin (`A1_ADMIN_TOKEN`, the
    A1 admin's); a token goes to `device.mjs` on standard input and to curl in a 0600 file, never on a command line. With neither, the system's own path (`sync.revoke`, bump, push): Python starts on LXC 800 and opens its session
    first, says `ready`, and revokes only on a `go` sent after the mark, so ssh, `docker exec` and Python's start are never in the time.
    `A1_SIGNOUT_TRIES` sets the tries (20).
  - **L2 #6:** "the gateway reported the slot to the device" is its own check (red while the item below was open; fixed on `a1/park`).
    Without a slot, the pickup would still run from `valet_info`'s slot.
  - **L2 #9 and #10:** "not rung" passes only with the device ready throughout (`no-ring`); after #8's restart every device must be back;
    #10 checks the gateway's 480 for Ada's device in its log (`"event":"auto_answer_refused"`, P6's, since the page) and #9 records Bob's.
  - **L2 #16** prints what `vox-gateway` and `vox-gateway.prev` now are: the re-run installs the build that runs, which keeps `.prev`
    (§12.5 as built), so the by-hand `--rollback` proves something only once another build is there.
  - **Not automated, and named where they fall:** a #7 route whose token is not given; the allocation toward 10.10.0.80 (#11); #14; #15;
    and in #16 the SIGTERM drain, `--rollback`, `set-gateway off` and the swarm (`seed-domain` is gone from vox-agent 0.4.0).
- **`phone-answer.xml`:** `-set answer_delay <ms>` sends 180 and rings that long first; a CANCEL meanwhile gets 200 and the INVITE 487. It
  waits in 250 ms steps listening for the CANCEL, because SIPp aborts a call that gets a message during a plain pause. Without `-set` it
  answers at once, as before. Run with SIPp 3.6.1 (Debian 12's `sip-tester`, installed in the runner's container for this; LXC 800's image is
  the same build) in all three cases.
- **LXC 800's SIPp image must be rebuilt for prove-apps.sh** (`scripts/sipp.sh build`, L1 step 8): its desk phones give `answer_delay`,
  which a scenario from before P9b lacks, and SIPp then refuses to start (`Can not set the global variable answer_delay`). **`lib.sh`'s
  phones give no `-set`** (review fix, 2026-12-12: the first build passed `answer_delay 0` there, so with an older image every proof that
  sources `lib.sh` would have run with no answering phones, and `scripts/sipp.sh start` discards SIPp's output), so prove-publish.sh,
  build-test.sh, protect-calls.sh and takeover-calls.sh run with either image. `lib.sh`'s `fresh()` and prove-apps.sh's phones now check that
  each SIPp still runs (`alive`, through the new `scripts/sipp.sh running`) and print a FAIL line naming the rebuild otherwise.
- **Fixed on branch `a1/park` (2026-12-12), was open for the lead (P6, P7): a park's slot never reaches the device.** Found by the harness
  against the testbed. The gateway acks
  `park` with the slot only after polling `live` (up to its park wait), while FreeSWITCH (fakefs too) BYEs the transferor as soon as the
  park is taken; the device's machine ends the call as `parked` on that `bye {transferred}` and drops the ack that comes after, slot and
  all. So `parked` never carries a slot to the user. One side should change: the gateway holds the transferor's `bye` until it has acked
  the park, or the machine takes a park's ack for a call that ended as parked. Until then the harness reports `slot: null` (and says why),
  `prove-apps.sh`'s "the gateway reported the slot to the device" fails (L2 #6 stays red), its pickup reads the slot from `valet_info` on
  the engine, and the harness's test against the testbed ends as an explicit xfail naming this item. Still so against main's testbed after
  P6's merge (2026-12-12).
  **The fix changes both sides, within the contract:** the machine takes a park's ack that comes after `bye {transferred}` (§11.6), and
  the gateway tells FreeSWITCH's bye at once and acks with the slot after it (§10.6 as built, P6's "Park and pickup"; its review moved
  the gateway off holding the bye until the ack, and added turns per domain, a budget, the emergency refusal and the REFER's answer for a
  BYE that crosses it). `test_against_the_testbed` now passes and asserts slot 5901 with no `note`; `prove-apps.sh`'s L2 #6 check stays
  as it was.
- **Open for P6: the testbed lists no browser origin.** Its hub has no `Origins`, so a browser, which always sends one, gets 403. The test
  runs Chromium through a relay that ends its TLS (pinned) and drops the upgrade's `Origin`; a `-origin` flag on the testbed would make
  the relay unneeded.

### 12.8 Things L1 and L2 must verify (no assumptions)

1. A **WS** (not WSS) registration on 127.0.0.1:5091 still gets a full WebRTC offer from FreeSWITCH. If it does not, fall back to WSS on 127.0.0.1 with a pinned self-signed certificate.
2. `sofia profile apps start` works with no FreeSWITCH restart and does not disturb `internal`'s registrations or the demo's calls.
3. The default dial string rings contacts on **both** profiles (`sofia_contact */…`); ring groups and pages reach `apps` contacts too.
4. `ring=app` rings only the app, for a direct call and **through a ring group and a page** (§9.6: the ring group dials `sofia_contact */…` and ignores the dial string, and `page.lua` uses it, so today a group rings the desk phones and a page reaches only the app). `ring=app` with no app registered goes where the site sends unreachable calls: voicemail when the user's voicemail is on (unanswered when it is off), or, at a site with `unreachable: none`, the `forward_user_not_registered` hang-up. `ring=desk` rings only the desk phone.
5. Two devices registered over one WS connection get separate INVITE forks (Request-URI user `pv-<id>`).
6. Unauthenticated REGISTER and INVITE on 127.0.0.1:5091 get 401/407, and 5090/5091 are unreachable from LXC 800.
7. fail2ban and the event guard never ban or count 127.0.0.1 on digest challenges.
8. FusionPBX's `upgrade.php --defaults` leaves the `apps` rows unchanged. *(2026-12-12: vox-agent 0.4.0 dropped `seed-domain`, which ran it, because it changes every domain on the engine. It is now a by-hand check in a FusionPBX upgrade window: read the apps rows before and after; never run it on CT 610 for this alone.)*
9. `limit_max=5` counts once per call per extension, whatever the forks; and whether the emergency route comes before the limit (read the dial plan; never dial).
10. The valet auto-slot and retrieve codes on 5.5.12, and what transferring to an occupied slot does. For P8's `parked` reader, check what `valet_info park@<domain>` prints for a parked call: the lot key's form (`5901`, `*5901` or `01`; `live`'s `lot_key` shows it), which fixes `PICKUP_TEMPLATE`, for a direct park on `*5901` and for an auto park on `*5900`. Also check that `uuid_getvar <uuid> transfer_source` gives the park time (§12.4 "As built").
11. The CANCEL `Reason` header when another fork answers.
12. ICE-restart re-INVITE; hold through a `sendonly` re-INVITE with hold music.
13. RFC 4733 DTMF from Chrome on the Opus leg, and the INFO fallback.
14. coturn allocation refresh past the TTL, and relay refused to 10.10.0.80. Relay to the media address works on an RTP port, and UDP
    relayed there to a port outside the RTP range (161, 5060) is dropped by the relay drop line (its packet counter rises; FreeSWITCH
    logs no REGISTER).
15. `live` reports `profile: apps`, and the dashboard filter works.
16. A page with auto-answer does not reach apps.
17. A number with `#` (the gateway sends it as `%23` in the Request-URI, as RFC 3261 requires) reaches the dial plan as `#`: a feature
    code ending in `#` works from the app as from a desk phone (P6 review, 2026-12-12).
18. A park from the app: the order of FreeSWITCH's NOTIFY, its BYE of the transferor and the transferee's entry in `valet_info`; and what
    of the parked channel names the transferor (a channel variable such as `transfer_source`, `refer_uuid` or `sip_refer_*`, compared
    with the transferor's `sip_call_id`), so a lot entry can be tied to the gateway's dialog and a desk phone's park in the same moment is
    never taken for the app's (P6's "Parks in a domain take turns", a1/park review, 2026-12-12).
19. Proof 13's transfer to a premium number (P6b, 2026-12-12): with FreeSWITCH's default blind transfer the gateway is told 200 before the
    dial plan runs, so the refusal cannot reach the device (`transfer_test.go` pins this: acked ok, ended as `transferred`). Settle
    whether the `apps` profile sets `confirm-blind-transfer` (P6's notes, "P6b": what FreeSWITCH then reports, and its three caveats: a
    block route's `hangup` sends no result and leaves the transferor parked up to 600 s; a ringing target reports past the gateway's 9 s;
    and a transfer's wait holds the device's session worker for up to 9 s, a 911 call included), or the proof's transfer check is
    recorded as found. Either way, read the NOTIFYs FreeSWITCH sends for a blind transfer from the app (whether sofia-sip sends its own
    100 Trying first), and their order against its BYE of the transferor.
    **Settled by P6c (2026-12-12):** the `apps` profile sets `confirm-blind-transfer` (§12.1), and the third caveat is gone: an emergency
    call's requests never wait behind a transfer, a park or a slow agent read (P6's notes, "P6c"). The first two stay as P6b describes
    them. **The lead's staging step:** first install the vox-gateway built from P6c (`gateway/scripts/build.sh`, `gateway/install.sh
    … --when-idle`) and check the admin status's `version`, since only P6c's gateway hangs up a park's transferor that
    confirm-blind-transfer keeps; then re-apply the apps profile with the new render (`apps-profile.sh check`, then `undo` and `apply`,
    then `verify`; P6c lists what it drops and what to read), then rerun proofs 5, 6 and 13.

---

## 13. The browser softphone (P10)

### 13.1 Who sees it

A signed-in person whose `GET /tenants/{tid}/me/lines` returns a line in state `ready` with a `device_url`, in a secure context with WebRTC. The `device_url` origin must be in the build's `VITE_GATEWAY_ORIGINS`; if it is not, the page says "Calling isn't available in this build". That makes a CSP mismatch visible.

Admins see device management (links, devices, codes) whether or not a gateway exists.

### 13.2 Structure

- **`web/src/calling/CallingProvider.tsx`:** mounted in `App.tsx`'s `Protected` around `<TenantProvider><Outlet/></TenantProvider>`, so calls survive navigation, organization switches and the two separate `<Layout/>` trees.
  - It holds one `CallingEngine` per device, created outside effects, with an idempotent connect (StrictMode).
  - It exposes `useCalling()`.
  - Engine and adapters are injected, so tests and the dev-only fake (`import.meta.env.DEV && VITE_FAKE_CALLING`, the DevTokenSource precedent) can replace them.
- **`web/src/calling/lock.ts`:** one owning tab per device through `navigator.locks.request('photonvox-calling:<device_id>')`, behind an injectable interface (jsdom has no Web Locks). Other tabs show "Calls are open in another tab." with a "Use here" button.
- **`web/src/calling/ringtone.ts`:** WebAudio, no asset. The "Turn on calls" click unlocks audio; after a reload a "Click to turn on sound for incoming calls" button appears if needed.
- **`web/src/calling/fakeEngine.ts`:** a non-test module, for tests and screenshots.
- **`web/src/components/CallBanner.tsx`:** through Layout's `banner` slot, shown at every size. Ringing shows Answer and Decline; a call shows its time, Mute, Hang up and a link to Calls.
- **`web/src/pages/Calls.tsx`** (route `calls`):
  - the line card;
  - the dialer (keypad and paste);
  - the active-call panel: Mute, Hold/Resume, Keypad, Transfer (picker from `/me/directory`), Park, Hang up;
  - call waiting, and the second-call view for attended transfer;
  - this session's recent calls (D20).
- **`web/src/pages/MyPhone.tsx`** replaces the `MyPhonePage` stub:
  - your lines;
  - "Turn on calls in this browser" (explains, makes the key, enrolls, asks for the microphone);
  - your devices, with "This browser" marked, last used, and Sign out;
  - where calls ring (read only unless P13 lands).
- **`web/src/pages/Users.tsx`** (admin, `vox.phone.enroll`), per user:
  - the linked person, or suggestions, with Link and Unlink;
  - the apps devices, with Sign out;
  - "Pair a phone": a modal with `XXXX-XXXX`, the payload text and a 15-minute countdown;
  - the P4 ring select.
- **`web/src/components/Layout.tsx`:** a nav item `{label: 'Calls', icon: 'calls', cap: 'vox.self.manage'}` shown only when the current organization has a callable line. It is kept out of the rule that trims "My phone" when the Dashboard shows, because admins make calls too. The sidebar stays within about 8 items.
- **`web/src/api/types.ts`:** `Line`, `AppDevice`, `PairingCode`, `LinkRow`, `DirectoryEntry`.
- **Icons:** only from the vendored set (`calls`, `numbers`, `phone`), each with a text label. New hang-up or transfer icons are a photon-ui change.

### 13.3 States and copy

| State | Shown |
|---|---|
| Not linked | "Your PhotonVox phone isn’t set up yet. Ask your admin to link your account to your extension." |
| Line not callable | "Calling from the browser isn’t available for this line yet." |
| Not enrolled | "Make and take calls in this browser." [Turn on calls] |
| Microphone denied | How to allow the microphone, per browser. Calls stay off. |
| Connecting / Reconnecting / Available / Offline | A status badge, never color alone |
| Another tab | "Calls are open in another tab." [Use here] |
| Signed out (4410) | IndexedDB record deleted, state cleared. "This browser was signed out of calls." [Set up again] |
| Not recognized (4401 after 60 s) | "This browser isn’t recognized. Set it up again." |
| Calls | Incoming (Answer, Decline); Dialing; Ringing; Active; Held; Consulting (Complete transfer, Cancel); Ended or failed, with the reason in a plain sentence |
| Emergency (`route()` gives `voip911`) | Placed at once with an "Emergency call" banner; never delayed or confirmed |
| Presence (P11) | A People list on Calls: name, extension, state as text plus icon; click to call or transfer; parked calls for pickup. While the gateway says its states are stale (vox-agent's `live` has failed for 30 s; P6c, `presence_stale`): "PhotonVox can’t check who’s available right now, so these are the last known states. You can still call and transfer.", the badges plain (dashed, no status color, "last known" for screen readers), no parked calls |

### 13.4 Headers and configuration

- `web/nginx.conf`: `Permissions-Policy: camera=(), microphone=(self), geolocation=(), payment=()`. `connect-src` gains `__GATEWAY_ORIGINS__`.
- A new build argument `VITE_GATEWAY_ORIGINS`, default empty, wired through the Dockerfile ARG/ENV and sed step, `docker-compose.yml`'s web build args, `src/config.ts` and `vite-env.d.ts`.
- The gateway URL itself always comes from vox-api.
- **A gateway's host is a name or an IPv4 address, never an IPv6 one** (decided 2026-12-12, after P3): a CSP source cannot hold an IPv6
  address (its grammar has no brackets), so the web's `GATEWAY_ORIGIN` (`src/config.ts`) and the Dockerfile's check refuse one, and
  vox-api's `set-gateway` refuses a `device_url` with one in every environment (`manage.device_url_problem`), so it can never write an
  address every browser would show as "Calling isn't available in this build". The calling contract's IPv6 connect host (`[fd00::60]:8443`)
  stays for the signing string; a native app could dial one, but `device_url` is one per instance for every device.
- Dev: `getUserMedia` needs a secure context, so use `http://localhost:5183` through a tunnel. Accept the staging certificate once by opening `https://10.10.0.60:8443/healthz`.

### 13.5 Tests

- `web/src/pages/calling.test.tsx`:
  - nav visibility (line, no line, plain user, admin);
  - setup with a stubbed `POST /me/devices`;
  - incoming answer and decline;
  - controls, transfer (blind and attended) and park;
  - the signed-out wipe;
  - another tab;
  - microphone denied;
  - My phone list and sign-out;
  - the Users apps section and pairing modal gated by role, through `<App/>` with `bare: true`.
- `vi.stubGlobal` for `navigator.mediaDevices`, `navigator.locks`, `RTCPeerConnection`, `WebSocket` and `indexedDB`.
- The browser glue lives in `packages/calling/src/web` with its own thresholds, so web's ratchet is not strained.
- `ALL` in `src/test/helpers.tsx` and `scripts/screenshots.mjs` is unchanged (no new capability). Bring `screenshots.mjs` level with `roles.py`: it lacks `vox.entry.manage`.

### 13.6 Screenshots

`web/scripts/screenshots.mjs` adds `VITE_FAKE_CALLING=1`, the fake-media Chromium flags, fixtures in `answers(who)`, and these PAGES rows:

| Row | Route | Who |
|---|---|---|
| `calls-setup` | `/org/cedar-works/calls` | user |
| `calls-ready` | `/org/cedar-works/calls` | user |
| `calls-incoming` | `/org/cedar-works/calls` | user |
| `calls-active` | `/org/cedar-works/calls` | user |
| `calls-transfer` | `/org/cedar-works/calls` | user |
| `calls-mic-blocked` | `/org/cedar-works/calls` | user |
| `my-phone` | `/org/cedar-works/my-phone` | user |
| `my-phone-not-linked` | `/org/cedar-works/my-phone` | user |
| `users-apps` | `/org/cedar-works/users` | admin |
| `pairing-code` | `/org/cedar-works/users` | admin |
| `users-ring` | `/org/cedar-works/users` | admin |
| `calls-people` (P11) | `/org/cedar-works/calls` | user |
| `calls-people-transfer` (P11) | `/org/cedar-works/calls` | user |
| `calls-people-stale` (P6c) | `/org/cedar-works/calls` | user |

Each row is shot at 1440×900, 820×1180 and 390×844 and looked at.

### 13.7 Built (P10, 2026-12-12): where it differs from 13.1–13.6

**Structure.** The softphone's state lives outside React in `web/src/calling/hub.ts` (`Hub`): one session per line a device can use, each
the **real** `SignalingClient` and `CallingEngine` of `@photonvox/calling`. `CallingProvider.tsx` makes one Hub per signed-in page (never in
an effect) and holds it while mounted; StrictMode's unmount and mount connect once (the last release lets go a tick later). `useCalling()`
reads it through snapshots. It is mounted at the top of `App.tsx`'s `Protected`, **above** the sign-in's own states (§13.2 put it inside the
ready branch, so any change of auth status, such as a 401 from a refused renewal, unmounted it and cut every call, 911 included). What the
browser gives is one injected object, `CallingDeps` (`deps.ts`: key maker and store, transport, media, clock, Web Locks, ringer, microphone
permission, support check, browser name, the build's gateway origins); `browserDeps()` fills it with `@photonvox/calling/web`. Beside the
plan's files: `copy.ts` (every sentence), `components/LineStatus.tsx` (a line's badge, words and its one action) and `pages/UsersApp.tsx`
(the admin side of Users).

**The fake runs the real engine.** `fakeEngine.ts` is a scripted gateway (a `Transport` that speaks `contract/calling/v1`: hello, ready,
acks, the follow-ups of a call, transfer and park, and `ring`, `cancel`, `bye`, `signOut`, `replace`, `drop` on a test's word) with fake
peers, keys, key store, locks, ringer and microphone. The pages' tests and the screenshots therefore run the package's own client, machine
and engine; only the network, WebRTC, WebCrypto, IndexedDB, Web Locks and WebAudio are fake. Every frame it sends passes the package's guard
(`fakeEngine.test.ts`), and it records any frame the device sends that the guard refuses: every hub and page test asserts, after it runs,
that its fake gateways refused nothing. **Tests inject `CallingDeps`** in place of §13.5's `vi.stubGlobal` of the browser's globals:
`CallingProvider` takes them, so a page test never reaches the browser. The production wiring, `browserDeps()`, is driven once
(`adapters.test.ts`): a Hub on stubbed IndexedDB, WebSocket and Web Locks with Node's real WebCrypto loads a stored device, signs its
connect and holds its lock. It is loaded only in development with `VITE_FAKE_CALLING` (a dynamic import behind `import.meta.env.DEV`, which
Vite folds to false in a production build); the smoke run greps the built image for its mark (`FAKE_MARK`, used as the fake session's id),
and a development build with the fake was checked to carry it, so the grep can find it.

**Who sees it, and where calls ring.**
- Lines are read for every organization where the person is a **direct** member with `vox.self.manage` (P2: a partner grant holds no
  link), not only the organization on screen, so a call rings whichever organization is open. Calls on another organization's line
  transfer by number only (the Calls page holds its own organization's directory). Where no lines are read (a partner's grant), Calls
  and My phone say "You have access to this organization through a partner, so no PhotonVox phone here is yours." rather than loading.
- The call banner shows on every page but Calls (which has the controls): Answer and Decline, or the time, Mute, Hang up and a link to
  Calls; the number beside a caller's name. Layout leaves the banner slot empty when there is nothing to show.
- **Calls** in the sidebar goes after the Dashboard, or first; the brand's home link follows the first item, so it is Calls for a user with
  a callable line.
- A line's gateway must be in the build's `VITE_GATEWAY_ORIGINS`, and so must the URL a device stored at enrollment (it is what the device
  dials and signs, D9). A device whose stored URL is not the line's `device_url` now (P3's `set-gateway` moved the gateway) is never
  dialed: the line shows *Setup needed* with "Set up again" (below, *After P3*).

**Setting up.** "Turn on calls" asks for the **microphone first**, then makes the key, proves it and enrolls (§13.2 lists the key and the
enrollment before the microphone): a refused or missing microphone leaves no device on the line's ten. The click also unlocks audio. A
device enrolled but not kept (the key store failed after the POST) is signed out again. "Set up again" after *not recognized* (4401 for 60
s, or a stored key that cannot sign) signs the old device out once the new one is enrolled. Signing this browser out from My phone deletes
its key at once (the gateway's 4410 would too), and is refused while **any** call is up on it (the button is disabled and says why). The
sentence under "Turn on calls" follows the line's `ring`: everywhere (here and the desk phone), app only (here, not a desk phone) or desk
only (calls can be made here; incoming calls ring only on the desk phone, D10). **One setup per line per browser:** setting up holds the Web
Lock `photonvox-enroll:<slot>` (a second tab's click meanwhile is told "Calls are being turned on for this line in another tab"), and reads
the key store again first, so a device another tab set up is taken up rather than a second one enrolled (never one this tab let go). The tab
lock stays per device (§13.2).

**States.** As §13.3, plus: *Not set up*, *In another tab*, *Microphone blocked*, *Signed out*, *Not recognized*, *Reload needed* (another
tab, a newer build, upgraded the key store: `IdbKeyStore` fails with `VersionError` until a reload, P7), and the gateway's own line state
while connected (*Offline* with its reason: registry stale, credential refused, no credential, engine unavailable). *Offline* before the
first session; *Reconnecting* after one. A blocked microphone keeps the client from starting (calls stay off, the desk phone rings alone)
and says how to allow it in this browser (Chrome and Edge, Firefox, Safari, others), with "Try again"; the session starts when the
permission changes. Blocked **after** the client started (or once a 911 call started it), the client keeps running, so 911 still goes
through, but the line shows *Microphone blocked*, ordinary calls cannot be dialed, and each call that rings is declined `busy` on this
device at once: it never rings out loud and offers no Answer (the desk phone rings on), and recent calls say "Missed: the microphone is
blocked in this browser."

**911.** In every state that has a device in this browser, 911 is placed at once, never delayed or confirmed: with the microphone blocked
(the engine starts the waiting client, and the call goes on without the microphone, P7), from a tab that does not own the device (the lock
is taken back at once), while reconnecting (P7's waiting notices) or not recognized. The dialer's button reads "Call 911" for any
emergency number and is never disabled for one; ordinary calls need *Available*. `route()` is given `COMMON_EMERGENCY` (911 only, P7) and
both outside-line prefixes, 8 and 9: the browser does not know its site's prefix, and 8911 and 9911 are reserved, never extensions. P7's
notices show: `no_microphone` and `control_lost` stay on the call (`CallView.noMicrophone`, `controlLost`), `emergency_waiting` and
`emergency_no_line` while the call waits, others for 8 s. An emergency call is never offered Hold, Transfer or Park, and the page carries an
"Emergency call" banner.

**Calls.** The dialer takes the keypad and paste (`route()` reads `tel:`, dashes, brackets and spaces). A call shows its other party by
caller ID name, else the number. Only a call the person **made**, on one of the organization's own lines, to one of its extensions takes the
name from the company directory (`GET /me/directory`, read once by the page): an incoming number is the caller's claim, and the gateway does
not say which calls are internal, so an outside caller sending `100` is never shown as a colleague. Transfer: the directory (yourself left
out) or a number; "Transfer now" is blind, "Talk first" dials the target (call waiting holds the caller) and the consultation call offers
"Complete transfer" (`attend(caller, consultation)`) and "Cancel transfer" (hang up, resume). The hub keeps which call is whose
consultation, so it survives navigation. Recent calls are this session's (the engine's last 50, D20) with the times the hub keeps (start,
answer, end) and "Call back", which dials from the line the call was on while it is available, and is never offered for an emergency call
(911 is placed from the dialer only). One sound for the page across lines (a ring anywhere, the call-waiting beep while any call is up);
"Click to turn on sound for incoming calls" shows in the banner and on Calls while the browser keeps audio off.

**Web Locks.** One owning tab per device as §13.2; without Web Locks every tab may run the session, and the gateway's 4409 settles it. A
tab whose lock was taken keeps its session until the gateway replaces it (4409), so a call there is not cut by the lock alone.

**A call is never left without its controls.** A session is shut only after its ordinary calls end cleanly (bye, cancel, or `busy` for one
ringing here; each peer closed), and never while it holds an emergency call. A session whose line or organization goes away, or whose page
lets the hub go, while a call is up stays ("retiring") until that call ends, refusing new calls `busy`. While a call (not one only ringing)
is up, a sign-in that ends or fails (a 401, a refused renewal, PhotonID unreachable) shows "You're on a call" or "Emergency call in
progress" with the call's controls instead of going to PhotonID; the redirect follows once no call is left (D15 for 911). Sign out in the
account menu waits for a 911 call ("You can sign out after the 911 call ends.") and hangs up ordinary calls before leaving the page.

**Users (admins).** A *PhotonVox app* column (shown with `vox.phone.enroll` and once the links are read; a failed read, such as no phone
system, hides it) with the linked person or the email suggestion and the active device count, and "Manage": the link (one-click
suggestions, a person list, Link, Unlink, with the warning that a change signs the line's devices out), the devices with Sign out, waiting
codes with Cancel, and "Pair a phone" (the code, its link as text, and a countdown that ends in *Expired*). "Link all suggested (n)" sends
one PUT per user with exactly one suggestion (P2 has no bulk route). With the column the table stacks into cards below 1000 px
(`pv-table-wide`), so a tablet in portrait shows every column. P4's "app only" note now shows only for a user with no active device
wherever the device list can be read (§9.6).

**Headers and configuration.** As §13.4. `config.gatewayOrigins` comes from the build only, never from an injected `PV_CONFIG`, because the
CSP is written from the same build argument. The image build fails on an origin that is not `wss://host[:port]` in lower case (it would
otherwise land in the policy as written); globbing is off in that step.

**Screenshots.** `scripts/screenshots.mjs` takes a scenario per row (sessionStorage `pv-fake-calling`) and click sequences, and adds a
`calls-banner` row (the banner on My phone) to §13.6's. `ALL` there gained `vox.entry.manage`.

**Merged with P2 and P3** (main at `c80499f` merged into `a1/p10`, 2026-12-12), then reconciled route by route against
`api/app/routes/devices.py` as built (§8.3 and P2 "Built"). The shapes P10 had assumed from P2's branch at `105a4d5` held in substance; what
the reconciliation changed is listed after the table. No API change was needed.

**P2's routes as the web calls them (as built).** `src/api/types.ts` describes each answer as its handler writes it and each request body
as its Pydantic model reads it. `src/api/fixtures.ts` (test data, never imported by the app) holds one answer of each route, copied from
`api/tests/api/test_devices.py`, and every refusal the web handles with its status and vox-api's sentence; tsc holds the types to its key
lists (`keysOf`) and its code and value lists (`every`). `src/api/devices.test.ts` reads vox-api's own source (`routes/devices.py`,
`devices.py`, `models.py`, migration 0011, `deps.py`, `routes/phone_system.py`) and fails, naming the route, when a handler writes a key the
types lack or lacks one they have, when EnrollIn, Proof or LinkIn differ from what the web sends, when a refusal's status, code or sentence
differs, or when the line states, revoke reasons, platforms or ring values change; it also checks that the browser's labels, `VERSION` and
keys (WebCrypto's and the fake's: the 91-byte uncompressed P-256 SPKI) pass vox-api's patterns. The hub's and pages' fakes and the
screenshot fixtures answer as these do (a DELETE answers 200 with JSON, not 204).

| Route | vox-api answers | The web |
|---|---|---|
| `GET /tenants/{tid}/me/lines` | `{lines: [Line]}` by user key, only at sites the grant reaches (a line elsewhere is left out, not a state). A user no longer published: `extension`, `name`, `site_id` null, `ring` `everywhere`, state `not_published`. `device_url` only while `ready`. | Read for direct members with `vox.self.manage`. A line that is not `ready` says why in its state's words on My phone and Calls (`copy.LINE_STATE`): its own sentence for `not_published` and `no_credential` ("until your admin publishes the phone system again"); "isn't available for this line yet" for `adopted` and `no_gateway`. |
| `POST /tenants/{tid}/me/devices` | Body EnrollIn (`EnrollBody`, exactly). 201 `{device_id, gateway_url, line: {user, extension, name}}`. 403 `organization_suspended` (tenant_ctx's sentence for people, the REFUSALS one for Photon staff), `not_linked`, `site_not_reached`; 409 the line's four states, `too_many_devices`, `key_in_use`; 422 `bad_proof`, `stale_proof`; 422 with FastAPI's list and no code for a body it cannot read (a key that is not the uncompressed P-256 SPKI, a published test key); 429 after 20 an hour. | Each coded refusal is shown in vox-api's sentence. The six that say the line changed since it was read (`not_linked`, `site_not_reached` and the four line states) read the lines again, so the page then shows what is true (the line gone, or its state). 429: "Calls were turned on too many times in the last hour. Try again later." 422 without a code: "PhotonVox couldn't use this browser's key, so calls weren't turned on…". |
| `GET /me/devices` | `{devices: [MyDevice]}`: the device plus `tenant_id` and `organization` (null once the person no longer sees it), newest first, signed-out ones too. Only devices enrolled with PhotonID: a paired device has no person. | My phone lists the active ones. |
| `DELETE /me/devices/{id}` | 200 `{revoked_at}`, the same again for one already signed out; 404 for a device that is not the person's (or not there). | A 404 means nothing of theirs is left to sign out: "Sign out" on this browser deletes its key anyway; on another device the list is read again, with no error. Any other failure is said and keeps the key. |
| `GET /tenants/{tid}/me/directory` | `{people: [{user, name, extension, site_name}]}` by name, at the sites the grant reaches; empty without a line here. | As before. |
| `GET /tenants/{tid}/devices` | `{devices: [TeamDevice]}`: the device plus `person_name` (null for a paired device), active first, then newest. | The app column's device counts and the modal's list. |
| `DELETE /tenants/{tid}/devices/{id}` | 200 the device alone (no `person_name`), also one already signed out; 404 outside the admin's sites. Works while suspended. | The lists are read again after it. |
| `GET …/phone-system/links` | `{users: [LinkRow], people: [LinkPerson]}`, users by extension at the admin's sites; `email` always present (null without one); a link's `name` and `email` null when its person is gone; `people`' `email` is '' for someone invited without one; 404 `no_phone_system`. | A failed read hides the column (as before). |
| `PUT …/users/{user}/link` | Body LinkIn `{person_id}`. 200 `{user, person_id, linked_by, linked_at}` (the same person again changes nothing). 422 `not_published` (a 422 here, not the line's 409) or `not_a_member`; 404 outside the admin's sites or `no_phone_system`; 403 `organization_suspended` for anyone but Photon staff. | Sentence; the lists are read again after every answer. |
| `DELETE …/users/{user}/link` | 200 `{user, devices_signed_out}`; 404 when there is no link (another admin ended it). | As PUT. |
| `POST …/users/{user}/pairing-codes` | 201 `{id, code, payload, expires_at}`. 403 `organization_suspended` (also for staff); 409 the line's state (a code only for a line a device could use) or `too_many_codes`; 404; 429 after 30 an hour in the organization; 503 `try_again`. | "Pair a phone" is offered only where the engine serves the app and the phone system was built by PhotonVox (`apps` and not `adopted`, the facts behind `no_gateway` and `adopted`); elsewhere the modal says "The PhotonVox app isn't available on this phone system yet, so no phone can be paired." 429: "Too many pairing codes were made in this organization in the last hour. Try again later." Others: vox-api's sentence. Lists read again. |
| `GET …/phone-system/pairing-codes` | `{codes: [PairingCode]}` waiting, oldest first; `hint` 2 characters. | As before. |
| `DELETE …/phone-system/pairing-codes/{id}` | 200 the code as it is then (also one used, canceled or expired); 404. Works while suspended. | Lists read again. |

What the reconciliation changed in the web: `Line.device_url` may be null; `LinkRow.email` is always present; `AppDevice` (the handler's
`_device`) split from `MyDevice` and `TeamDevice` (no device carries both extras); `revoked_reason` is the migration's union; new types for
the request bodies (`EnrollBody`, `LinkBody`), the answers the web did not type (`Linked`, `Unlinked`, `SignedOut`) and each route's
refusal codes (`EnrollRefusal`, `LinkRefusal`, `CodeRefusal`); `client.errorOf` (the one place a refused answer becomes an `ApiError`) and
`client.ignoreNotFound`; the
handling in the table's right column (re-reading after a stale-line refusal or any admin answer, the two throttles' and the unreadable
body's sentences, a 404 sign-out, the line states' words, no "Pair a phone" where every code is refused); and the screenshot fixtures (the
my-phone row's iPhone was a paired device, which `/me/devices` never lists).

**After P3 (review against main, 2026-12-12).** Six findings against P2 and P3 as built, each fixed with a test:
- *The gateway moves.* `set-gateway` can write a new `device_url` (keeping every device, or after `off`, which signs them out). A session
  compares the device's stored `gateway_url` with the line's `device_url` (as URLs: `wss://GW:443/…` is `wss://gw/…`) when it begins, and
  again at each read of the lines: a different one is the phase `moved` (*Setup needed*: "The phone system's address for calls changed
  since this browser was set up. Set it up again to use calls here.") with "Set up again", which enrolls a new device and signs the old one
  out (the not-recognized path). Before, the browser kept dialing the old address, or, with only the new origin in the build, ended at
  *not in this build* with nothing to click. A running device is let go only once its stored URL differs, never while a call is up (the
  next read after the call does it) or while it is being set up. The device is not pointed at the new address in place: it signs the URL it
  stored at enrollment (D9, the contract's connect host). An enrollment answered with another `gateway_url` than the line named reads the
  lines again. In `moved` there is no engine (as in *not in this build*), so the Calls page offers no dialer there.
- *IPv6 gateways:* §13.4.
- *Users, site-limited admins.* The draft lists every user, the links only the published users at the admin's sites: a user with no link
  row whose draft site is outside the admin's `scope` shows "Not at your sites" in the app column, not "Publish first".
- *My phone's ring.* "Where calls ring" reads "As set on the engine" for an `adopted` line (D11) and is left out for `not_published` (vox-api
  fills in `everywhere` there).
- *A full line.* `too_many_devices` counts paired phones, which `/me/devices` never lists, so the web says "This line already has 10
  devices. Sign out one you no longer use under Your devices on My phone, or ask your admin to sign one out." (`copy.ENROLL_LINE_FULL`;
  `devices.test.ts` holds its 10 to `devices.MAX_DEVICES_PER_LINE`). vox-api's sentence stays for pairing (an admin sees every device).
- *Admins' own lines.* Layout reads the person's lines again on every page opened in the organization, and the Users page after every
  admin answer (link, unlink, "Link all suggested"), so Calls appears once a link, a publish or a gateway change makes a line callable,
  without a reload. "My phone" stays out of an admin's sidebar but is in the account menu for a direct member with `vox.self.manage`
  (not partner staff, who hold no line), so their devices and Sign out stay reachable.

**Open.**
- The pairing link (`<web origin>/pair#CODE`, P2) is for A3's app to scan; the web app has no `/pair` page, so a browser that opens it lands
  on the sign-in and then the home page, and the code is not used.
- vox-api's throttles answer `Retry-After: 60` also for the hour-long ones (enrolling, making codes); the web does not read it and says
  "in the last hour".
- A tab that placed 911 with the microphone blocked stays connected after the call (stopping the client again would make the next 911
  `offline`: the engine starts only an idle, replaced or not-recognized client). Since the review fixes, its calls are declined `busy`
  at once there (*Microphone blocked*, above) rather than ringing and failing; the gateway still offers them to this device first.
- A key whose line is no longer listed stays in IndexedDB: `KeyStore` has no list. It is refused (4410) if the line comes back with it
  signed out.
- The two race guards in `hub.ts` (a client replaced while its lock was being taken; a lock lost after it was replaced), the pruning of a
  refused call's mark once it leaves the last 50, the Reload button's `location.reload()`, and the Calls page's wait for the development
  fake (with the provider above the sign-in, the fake is in before the page opens) are the untested statements of P10's calling code.
- The page that holds a sign-in during a call has no screenshot row (§13.6 does not list it; the screenshot harness has no way to end a
  sign-in).
- A sign-out started from PhotonID itself, or the tab being closed, still ends the page and its calls: only what PhotonVox's own page does
  is held.
- `packages/calling` needed no change. A `CallView` carrying its start and answer times would let the hub drop its own.

---

## 14. Staging integration (lead)

**Before each session:**
- tell Connor if a restart may be needed (CT 610 carries the production demo);
- run `scripts/staging-check.sh`;
- note the demo's registrations and calls.

**After each session:**
- run `staging-check.sh` again;
- update ENGINE.md (what is installed) and BUILD-LOG (what was proven, with numbers).

### L1: M1, the first call

1. `a1-firewall.sh apply`.
2. `webrtc.sh apply`.
3. `apps-profile.sh check`, then `apply` and `verify` (`start`, during demo traffic; §12.8 items 1, 2, 6).
4. `engine/coturn/install.sh root@10.10.0.60 … 10.10.0.60 10.10.0.60 --test-cert`.
5. `gateway/scripts/build.sh`, then `gateway/install.sh root@10.10.0.60 ~/.ssh/vox_staging --admin 10.10.0.60:8782 --public 10.10.0.60:8443
   --test-cert --now` (P9b: `--test-cert` makes the self-signed pair and keeps its pin for the devices; coturn's `turn-secret` is kept, §12.5
   as built).
6. Update the agent on staging with P8 and the gateway secret.
7. `scripts/dev-stack.sh up` (with the P2/P3 build), `migrate`, `seed-a1` (P9b: it sets and proves the gateway, publishes, and pushes the
   registry, so no separate `manage gateway-push`; it writes the desk phones' passwords to the runner, §12.7 as built). `/v1/status` shows
   the domain.
8. `device.mjs pair` with 203's code, piped from `manage pairing-code`. `engine/staging/prove-apps.sh m1` runs steps 8-10 and prints what
   is recorded below. (P9b: run `scripts/sipp.sh build` once first, so LXC 800's SIPp image has `phone-answer.xml`'s `answer_delay`, which
   prove-apps.sh's desk phones give; with an older image SIPp exits at once and a FAIL line says so. The proofs that source `lib.sh` run
   with either image, §12.7 as built.)
9. Call the echo (`*9196`): Opus, DTLS-SRTP, the tone back, 0 lost.
10. A SIPp desk phone as 201: 203 calls 201, and 201 calls 203.

Record: connect to ready (ms), INVITE to `ring`, answer to 200, outgoing time to answer, gateway memory.

**M1** is reached when step 10 works both ways with audio.

### L2: M2, GATE A1 proofs and operational proofs (`prove-apps.sh`)

| # | Proof | Pass |
|---|---|---|
| 1 | Browser ↔ desk phone, both directions | audio both ways, Opus on the app leg |
| 2 | Browser → SIPp upstream; DID → 201 (desk and browser ring) | answered, audio, the site's caller ID |
| 3 | Browser ↔ browser | audio |
| 4 | Ring together: desk answers first, then browser answers first | the other stops; `answered_elsewhere` recorded |
| 5 | Blind and attended transfer | the far end lands on the target; nothing left in `show channels` |
| 6 | Park, then pickup from another device | audio after pickup; slot reported |
| 7 | Sign-out (self and admin): time from the API call to 4410, unregister and BYE | **p95 under 5 s over 20 tries**; the reconnect is refused |
| 8 | Dev API stopped: calls in and out work. The gateway restarted while the API is down serves from disk. | calls connect |
| 9 | `ring=app` (202): desk silent for a direct call, a ring-group call and a page; tab closed goes to voicemail (and is hung up at a site whose unreachable calls are hung up). `ring=desk` (204): browser not rung. | as stated; the ring-group and page results settle §9.6's open item before GATE A1a |
| 10 | A page to a group with 201 | the browser is not rung (480 counted) |
| 11 | Relay only (`iceTransportPolicy: relay`) over TCP and TLS through coturn on CT 610; an allocation toward 10.10.0.80 | connected through relay; the allocation refused |
| 12 | A captured `connect` replayed on a new socket; a signature by another key; a wrong host | 4401 each |
| 13 | From the browser: a blocked class and an international number refused by the engine; a transfer to an outside number obeys the transferor's class (SIPp upstream numbers only; **never an emergency or service number**) | refused as on a desk phone |
| 14 | `limit_max` with a desk phone and three browsers; ICE restart after a forced network drop | recorded as found |
| 15 | The web softphone: dev web (localhost:5183) against the dev API (dev Zitadel at 10.10.0.80:8085, or REST answered as `dashboard-shots.mjs` does) and the real gateway, in headless Chromium | screenshots of a real incoming and a real active call look right |
| 16 | Operational: `install.sh --when-idle` during a call waits and restarts after it; SIGTERM drains; `--rollback` works; `set-gateway … off` drops every device in one push and the desk phone is unaffected, and an app-only user's desk phone rings again as P3 settles it (§9.6); 200 fake devices (`fakedevice` swarm on LXC 800) plus 8 browser calls, with memory and CPU recorded | as stated |

**Then clean up:**
- `webrtc.sh restore-spike`;
- remove `vox-spike-a0-echo` and `vox-spike-a0-turn` on LXC 800;
- leave `wss-binding 7443` listed for the next restart window.

Staging then matches what production would get.

### L3: presence

Colleagues' states change within 3 s for ringing, on a call and back, for desk phones and browsers. Parked calls appear for pickup. Record `live`'s cost per poll on CT 610.

---

## 15. Security checklist and threat model (P12)

### 15.1 Checklist

Sign each line with its test or evidence. *(Signed by P12, 2026-12-12: the GATE A1 report, Appendix A, gives each line's tests and
staging evidence. Every line has evidence; three hold an open part, marked here.)*

**Gateway:**
- [x] Connect: fresh single-use 32-byte nonce, 30 s; host bound from the device's own URL; P-256 only; 64-byte P1363 only (DER refused); uniform 4401; `signed_out`/4410 only after a valid signature by a tombstoned key.
- [x] Revocation checked on every request of an open session. Revocation pushed within seconds (L2 #7). An emergency call in progress survives (D15).
- [x] Origin allowlist; subprotocol required; per-IP and total caps; failed-connect blocks; 10 s to connect; 64 KiB frames; message rate. *(The caps hold before the upgrade too since P12's review: 20 connections per address, 1,000 in all.)*
- [x] Admin API: never wildcard or public; signature, skew and replay checked before the body; body cap; foreign instance refused; revision monotonic.
- [x] Registry sealed in transit and at rest; no plaintext on disk; credentials only for lines with devices; state 0600 in 0700; keys only in LoadCredential.
- [x] FreeSWITCH link loopback only; `apps` requires digest with no ACL bypass (L1/L2); no ESL; agent access limited to `live`. *(Open part: §12.8 item 6's probe, an unauthenticated REGISTER and INVITE to `apps` answered 401/407, is not recorded in the docs; the render's tests and every L1/L2 call running as its extension are the evidence: the GATE A1 report Appendix A.)*
- [x] Outgoing INVITEs from fixed fields only; `to` and transfer targets validated; Request-URI always in the device's own domain; call ownership.
- [x] Limits with the emergency exemption (generated test); auto-answer refused.
- [x] Logs: canary sweep; no SIP trace mode; numbers masked; status holds no secrets.
- [x] TURN: opaque usernames, short-lived credentials; coturn denies every peer but FreeSWITCH (L2 #11). *(Open part: the allocation toward 10.10.0.80 was not automated; TURN behind NAT, production only, is unproven: the GATE A1 report Appendix C #3.)*
- [x] Unit hardening; static `-trimpath` build; `go.sum`; `govulncheck` clean or recorded.

**vox-api:**
- [x] New tables have RLS from migration 0011; `gateway_push` and `engine_secret` system-only; `app_device` UPDATE limited by column.
- [x] Pairing codes: HMAC only, 15 minutes, single use under a lock (concurrency test), one live code per user, throttles, uniform 404, no API origin in the payload.
- [x] Enrollment: proof of possession; unique keys; at most 10 per line; explicit links; direct members only; site reach.
- [x] Every route has isolation and site-scope tests; `WHILE_SUSPENDED` holds only the two DELETE routes.
- [x] `engine_secret` read only inside `registry.build` through SystemSession; never in a response or log (canary).
- [x] Every action audited; no key, code or secret in details; `actor_source` at most 10 characters.
- [x] CRITICAL at 100%: `app/devices.py` and `app/gateway/registry.py`, plus the existing `deps`, `projection`, `validate`, `compile`, `fusionpbx`.

**Client and web:**
- [x] Non-extractable key, deleted on 4410; one owning tab; no SIP credential field anywhere in the types.
- [x] CSP unchanged except `connect-src` for the gateways; `microphone=(self)` only; the gateway URL checked against the build's list; no fake engine in production bundles.
- [x] `route()` at 100% branch with the generated test.

**Staging hygiene:**
- [x] `staging-check.sh` before and after; the guard untouched; `uuid_kill` only; spike leftovers removed or listed. *(Open part: `hupall` was run once on CT 610 in L2, BUILD-LOG 2026-12-12; `uuid_kill` only since. The leftovers are listed in ENGINE.md.)*

### 15.2 Threat model

| Threat | Defense | Proof |
|---|---|---|
| A stolen device keeps calling | No SIP credential on any device. Sign-out by the user or an admin reaches the gateway within seconds; the app wipes on 4410. A browser key works only while a page runs. | L2 #7; the web wipe test |
| A replayed or relayed `connect` | Per-socket nonce; the host comes from the device's own URL; TLS | vectors; L2 #12 |
| A forged, replayed or rolled-back registry | HMAC with replay protection; AEAD with instance, domain and revision as AAD; monotonic revision | registry and admin tests |
| Credentials read on the mgmtnet hub or the gateway's disk | Whole body sealed; stored as received | `TestStateFileHoldsNoPlaintext` |
| Cross-tenant use | Device bound to (phone system, user) in vox-api; per-domain index; Request-URI in the device's own domain; `unknown_call`; 404s; RLS | scenario 18; route walks |
| A colleague claims someone's extension | Explicit links set by admins and audited; direct members only; an email change does not move a link | `test_devices.py` |
| Pairing-code guessing or theft | 2^40 codes, 15 minutes, single use, throttled per IP and host-wide (about 9,000 guesses over a code's life against at most 50 live codes) | throttle and concurrency tests |
| Toll fraud through the app | Digest as the extension, so `toll_allow`, call classes and the locked block route (decision 29) apply; gateway limits; no header injection. **The spend breaker is not built (decision 17).** | scenario 4; L2 #13 |
| A compromised gateway host | It holds credentials only for app-enabled lines on its instance; no ESL; no database; `apps` cannot be reconfigured from vox-api (D2) | review |
| A compromised vox-api pushes a device with an attacker's key | Inherent to the design. Every registry change follows an audited row change; the sweep compares the gateway's devices with vox-api's and logs any device vox-api does not know. | review |
| coturn as a relay into the colo LAN | Deny every peer but FreeSWITCH | L2 #11 |
| DoS on the gateway or FreeSWITCH | Connection and message caps, failed-auth blocks, REGISTER pacing; desk phones never depend on the gateway | scenarios 11, 20 |
| Anything blocking 911 | `route()` never refuses; gateway limits and drain exempt emergency numbers; revocation leaves an emergency call up; 911 is never dialed in tests | generated tests; scenarios 10, 11, 15 |
| XSS using the browser's key | Strict CSP (`script-src 'self'`); the key cannot be extracted; device list and audit make misuse visible | review |

---

## 16. Production path (GATE A1a): proposal only

P12 writes these files as proposals. Nothing runs without Connor's go, per command. *(Written 2026-12-12: `engine/live/a1-check.sh`,
`a1-firewall.sh`, `apps-profile.sh`, `vox-gateway-live.env`, `vox-gateway-live.conf`, `coturn-live.conf`, and DEPLOY.md's "Proposed for GATE
A1a"; behind CT 600's NAT coturn takes `--external-ip` and two nat lines: P12 "Built".)*
- `engine/live/apps-profile.sh` (gate style, the same SQL template with `wan.auto` and CT 600's media addresses);
- `engine/live/vox-gateway-live.{conf,env}`;
- `engine/live/coturn-live.conf`, and CT 600's relay drop line (§12.6) in its rules.v4 and live before coturn is installed
  (`install.sh` refuses without it);
- snmpd on CT 600 (and CT 610) answers community `public` on every address, as FusionPBX's installer leaves it; only iptables keeps it
  in. Bind it to 127.0.0.1 (`agentAddress udp:127.0.0.1:161`) or drop the community, in the same window *(CT 600: DEPLOY.md A1; CT 610:
  the lead's staging step, the GATE A1 report §4)*;
- a DEPLOY.md section "Proposed for GATE A1a" with the read-only checks first (free ports, `-i lo`, fail2ban `ignoreip`, the dial string identical to staging's, `mod_opus` present, `show calls count`), then one change at a time with its undo and test calls (inbound to each HUEPC number, outbound, 933 where supported).

**Order on a new instance** (the gateway before the `apps` profile: the profile's confirm-blind-transfer keeps a park's transferor, and
only a gateway from P6c on hangs it up; P6c review, 2026-12-12):
1. the relay drop line, then coturn;
2. the gateway with an empty registry (P6c or later);
3. `mod_opus` live and persisted;
4. `apps` and `start`;
5. the agent update;
6. the production deploy with migration 0011;
7. `set-gateway`;
8. proof calls on a PhotonVox-built line.

**What a restart drops:**

| Restart | Drops | Never touches |
|---|---|---|
| vox-gateway | app calls still up after the drain | desk phones, trunks, 911 from desk phones |
| coturn | relayed app calls | everything else |
| `apps` profile | app registrations (re-registered) and app calls | `internal` |
| vox-agent | presence for a few seconds | calls |
| FreeSWITCH | every call on the instance | (only in a window Connor names) |
| vox-api or worker | nothing on calls; enrollment and sign-out wait | calls |

**Kill switches:**

| Scope | Command |
|---|---|
| One device | sign out |
| One instance | `manage set-gateway <x> off` |
| Gateway process | `systemctl disable --now vox-gateway` |
| Engine profile | `sofia profile apps stop`, rows disabled, cache cleared |
| coturn | `systemctl disable --now coturn`, iptables lines removed |
| Web | `VITE_GATEWAY_ORIGINS` empty |
| Database | none by schema once later migrations are applied: the chain is 0010 → 0011 (A1) → 0017 (Step 4) → 0015 (Step 5), so `alembic downgrade 0010` also drops Step 4's GDMS, phone and enrollment tables and Step 5's monitoring tables (CASCADE). A1 is switched off by the rows above (`set-gateway <x> off`, `VITE_GATEWAY_ORIGINS` empty); 0011's tables stay, unused. Dropping only them would need a migration of its own (not written). `downgrade 0010` was A1's switch only while 0011 was the head (2026-12-12 merge review) |

**Capacity:**
- about 2.5% of a core per transcoded app call (SPIKES §2a), so about 40 per core;
- gateway memory per device is measured in L2;
- CT 600 has 4 cores and 4 GB shared with desk phones and trunks, to measure before GATE A1a.

---

## 17. Needs Connor

| # | Question | Recommendation |
|---|---|---|
| 1 | D1: SIP over WS on localhost to `apps`, instead of SIP/TLS (ARCHITECTURE §18a, BUILD-GUIDE A1) | Confirm |
| 2 | D10: `desk` by not registering, `app` by a dial string | Confirm |
| 3 | GATE A1a: the gateway's public name per instance, port and certificate method | A name per instance under one zone (e.g. `<x>.gw.<infra>`), so the CSP can use a narrow wildcard; its own port (8443); ACME through DNS |
| 4 | TURN over TLS on 443 beside FusionPBX's nginx | A second public address if the colo can give one, else SNI multiplexing (`ssl_preread`) |
| 5 | coturn, relay ports, colo NAT forwards and hairpin (or a local DNAT) on CT 600 | The proposal files (§16) |
| 6 | mgmtnet: a grant to the gateway admin port widens `console` ("reads the FusionPBX and nothing else") | A new group for vox-api pushes, as DEPLOY.md already suggests |
| 7 | The `apps` profile on CT 600: `start` if L1 proves it safe, else a restart in a window | One quiet-hour window, test calls after |
| 8 | HUEPC (adopted) has no SIP passwords in PhotonVox | No app for HUEPC until GDMS (Step 4) makes a controlled rotation cheap; until then its lines show "not available yet" |
| 9 | Browser 911 in production before A4 (the site's address, not the device's location; RAY BAUM'S) | Production users only with A4 part 2, or with a clear notice and site-only use; 911 never blocked |
| 10 | The spend breaker (decision 17, not built) before app devices reach customers | Build it first, or a per-organization "the app may call outside" switch |
| 11 | D7: partner staff are never linked to a customer's extension | Confirm |
| 12 | D15: an emergency call survives revocation; D16: apps never take pages in A1 | Confirm |
| 13 | Suspended organizations: enrolled devices keep calling; enrollment refused | Confirm |
| 14 | Browser devices revoked after 30 days unseen; app calling stops accepting new connects after 7 days without vox-api contact | Confirm both numbers |
| 15 | New dependencies: Go `santhosh-tekuri/jsonschema/v6` (tests only); `ajv` and `fake-indexeddb` (dev only). No runtime dependency. The QR image library is chosen in A3. | Approve |
| 16 | Go toolchain: *decided by the lead 2026-12-12: 1.27.5 for PhotonVox (D18)*; the suite-wide pin (PhotonGuard, PhotonEdge on `~/.local/go` 1.27.4, same advisories) is Connor's call. Formerly: P5's govulncheck done-when unmet (2026-12-12): go1.27.4 has two reachable standard-library advisories fixed in 1.27.5 (P5 as built) | Bump the shared pin to 1.27.5 across repos (Makefile `GO_VERSION`, `scripts/test-all.sh`, D18) before L1, or accept the two advisories in writing with P5's mitigations |
| 17 | The time of any FreeSWITCH restart on CT 610 (it takes the production demo down) | Avoided if `start` works; else a quiet hour he names |
| 18 | Production deploys of 0011, the web image changes and P4 (each dormant until a gateway is set) | With the next deploy he approves |
| 19 | D10: *app only* is refused for a user whom a 911 call-back number rings directly (§9.6). The mirror case is not refused: a *desk only* user who called 911 from the app gets the call-back on the desk phone only. | Confirm the rule. Leave desk only as it is until A4 (app 911) |
| 20 | Pages for *app only* people: in A1 apps never take pages (D16), and FusionPBX's page sends the page only where the dial string points (the app), so such a person gets no pages anywhere (§9.6) *(L2 #9 recorded what a ring group and a page did for an app-only person on staging, as `prove-apps.sh` notes; the results are not in the docs yet: open for the lead, the GATE A1 report §3)* | Pages ring their desk phones (L2 to find how), or confirm "no pages" and say so under the choice |
| 21 | `set-gateway <instance> off` (the instance's kill switch) signs every app device there out, because the gateway's DELETE tells each one to wipe its key. It is refused while a user rings "app only" or "desk only", unless `reset-ring` republishes them ringing everywhere first, and while a version is being published there. It forgets the gateway before the DELETEs, so a DELETE that fails is not retried by running `off` again; the gateway is then stopped by hand (P3) | Confirm |

## 18. Not in A1

| Item | Where it goes |
|---|---|
| Push wake-ups (APNs VoIP, FCM), CallKit/Telecom, the push sender (only the `Pusher` hook and the `wake`/token columns exist) | A3 |
| Mobile and desktop apps (A2, A3). Native PhotonID clients: **done for Android** (`OIDC_APP_CLIENT_IDS`, `deps.APP_ROUTES`, [A3-SIGNIN.md](A3-SIGNIN.md)) | A2, A3 |
| Device-signed requests to vox-api (`current_device`, nonces, the `X-PhotonVox-Device` header, its CORS entry) | A3 |
| The QR image and scanning | A3 |
| 911 location for devices without cellular, the handoff on phones, the test number, Kari's Law events from the app (`route()` itself is built now) | A4 |
| Voicemail in the app; server call history (needs the CDR copy) | R2 voicemail; BUILD-GUIDE §5 `call` |
| DND and forwarding from the app (feature codes), contacts, favorites | later A increments |
| Credential rotation (decision 13) | with GDMS (Step 4) |
| Trickle ICE, call-quality reports, TURN byte metering, several gateways per instance, standby gateways | later; R2 |
| A Platform → Instances page with gateway health (the page is a stub today) | Step 1's page |
| Conference, video, chat, texting | R3 |
| Any production change: CT 600, mgmtnet, the production vox-api, the production directory catalog (unchanged by D8) | GATE A1a |
