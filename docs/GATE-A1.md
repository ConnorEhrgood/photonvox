# PhotonVox: GATE A1 report (the gateway, the engine side and the browser softphone)

**Written 2026-12-12 by A1's P12** (branch `a1/p12`, on `a1/p6c`), in BUILD-GUIDE §11's form: what was built and what changed in production,
the tests, what was verified where, and what is needed from Connor. Appendix A signs A1-PLAN §15.1's checklist line by line; Appendix B
gives the threat model's proofs; Appendix C is P12's security review of the whole A1 diff.

**In a few lines:** A1 is built (P0-P12, with P6b and P6c, all merged on `main`) and dormant in production (no instance has a gateway).
**On staging (CT 610), on the final build (vox-gateway f9724c1112f2, the `apps` profile with `confirm-blind-transfer`, vox-agent 0.5.0),
M1 passes 9 of 9 and M2's proofs 1-13 and 16 pass 49 of 49 in one run** (2026-12-12): browser and desk phone both ways, outside calls
with the site's caller ID, browser to browser, ring together in both orders, blind and attended transfer, park and pickup with the slot from
the gateway, sign-out within seconds (20 tries), calls with vox-api stopped, where calls ring, pages never ring an app, relay through coturn
over UDP/TCP/TLS, the gateway's refusals, call classes (including a transfer to a premium number now reported as refused), and the
operational install-when-idle; `--rollback` and the SIGTERM drain were also checked by hand (2026-12-12: a stop with one call up logged `drain_start`, the call and its audio carried on, 0 packets lost, and the gateway stopped about 1 s after the call ended). **Still by hand:** proof 14 (limit_max with three browsers; an ICE
restart after a network drop), proof 15 (the web softphone against the real gateway, which needs dev PhotonID sign-ins),
`set-gateway off`, the 200-device swarm, and L3's presence for desk-phone and carrier legs (the app leg reports `presence_in_domain` true on
staging). The security review found two gateway issues (fixed, with tests) and one production design gap (TURN behind CT 600's NAT: an
installer option and firewall lines, tested on a fake engine, unproven on a real NAT); its own review found three more gateway and firewall
issues and gaps in the GATE A1a steps, all fixed (Appendix C, items 4-9). **GATE A1 is ready for Connor's review**, with the by-hand items
above listed as open. Nothing in production changed.

---

## 1. What was built, and what changed in production

| Package | What (A1-PLAN §5) |
|---|---|
| P0 | `gateway/` and `packages/calling/` skeletons, make targets and gates, the web image built from the repo root, parallel-safe LXC 800 runs |
| P1 | `contract/calling/v1` and `contract/gateway/v1`: schemas, samples, invalid cases, vectors, proved in Python, Go and TypeScript |
| P2 | Migration 0011 (links, devices, pairing codes, `gateway_push`, the instance's gateway), `app/devices.py` (CRITICAL), the device routes |
| P3 | The registry build, seal and push (`app/gateway/`), revocation hooks, the sweep, `manage set-gateway`/`gateway-push`/`gateway-status`/`pairing-code` |
| P4 | Where calls ring (everywhere, app only, desk only) in the document, validation, compiler and builder; the Users page |
| P5, P6, P6b, P6c | vox-gateway: devauth, registry store, admin API, sessions, limits, TURN, logs, status; SIP to the `apps` profile, calls, transfer (acked on its result), park and pickup, the urgent lane for emergency calls; fakefs, the testbed |
| P7 | `@photonvox/calling`: the call machine, the signaling client, device keys, browser adapters, `route()` |
| P8 | vox-agent's gateway-only secret (`live` alone) and `parked` in `live`; 0.5.0's `presence_in_domain` (P11) |
| P9a, P9b | The `apps` profile render and script, `webrtc.sh`, coturn's installer, the firewall lines, the staging checks; the gateway's installer and unit, the A1 seed, the headless harness, `prove-apps.sh` |
| P10 | The browser softphone: Calls, My phone, the Users page's app column, pairing codes |
| P11 | Presence: the gateway's fan-out from `live`, `PresenceWatcher`, the People list |
| P12 | This report; the security review's fixes (Appendix C); OPERATIONS.md; ENGINE.md's A1 section; DEPLOY.md "Proposed for GATE A1a" with `engine/live/` proposal files |

**Production:** nothing changed. Migration 0011 is on `main` since P2 and P3's merge, not deployed (DEPLOY.md's runbook step 3 deploys it
with Step 4's and Step 5's work). No instance has a gateway, so no line is callable and the softphone shows nowhere.

**Staging (CT 610; also production's demo engine):** the `apps` profile on 127.0.0.1:5190/5191, Opus, coturn, vox-gateway, vox-agent's
gateway secret and the `photonvox-a1-*` firewall lines, installed in L1 without a FreeSWITCH restart (ENGINE.md, "A1 on staging"). The dev
stack on LXC 800 holds the A1 test organization (`a1.vox.test`).

## 2. Tests: where they ran

On P12's branch (`a1/p12`), 2026-12-12, run again after the fixes to the review of P12 (Appendix C, items 4-9); no API code changed in P12,
so the API suite is the branch's own.

| Suite | Where | Result |
|---|---|---|
| `COVERAGE=1 scripts/remote-test.sh` (the API) | LXC 800 (`VOX_TEST_PROJECT=photonvox-test-p12`) | **2,247 passed, 7 skipped**; coverage 99%; **every CRITICAL module at 100%**, `app/devices.py` and `app/gateway/registry.py` among them (28 modules: access, roles, deps, oidc, rls, sync, projection, validate, compile, classes, blocking, policy, emergency, fusionpbx, defaults, domains, features, the monitor's five, devices, gateway/registry, GDMS signing and credentials, phones' rules and routes) |
| `make test-gateway` | the runner (Go 1.27.5, `-race`) | see §2a below |
| `make test-calling` | the runner (with the testbed's e2e) | see §2a |
| `make test-web` | the runner | see §2a |
| `pytest engine/tests` | the runner (a real PostgreSQL 15, the fake engine) | see §2a |
| `pytest agent/tests` | the runner | see §2a |
| `govulncheck ./...` (v1.10.0, Go 1.27.5) | the runner | No vulnerabilities found |
| `gateway/scripts/build.sh` twice | the runner | the same SHA-256 both times (`4089b821…` at `135ed59`, P12's last code commit; the version names the commit, so each commit builds its own) |

### 2a. The runner's suites at P12's head

All passed, run once each in sequence on the runner (2026-12-12, at P12's last code commit, `135ed59`):

| Suite | Result |
|---|---|
| `make test-gateway` | vet clean; every package passes under `-race`; the gate's self-test (10 cases) and every target at 100%: `internal/devauth` (42 statements), `internal/registry` (349), `internal/limits` (154, with the listener), `internal/session/revoke.go` (35), `internal/presence/derive.go` (23), `presence.go` (284). `internal/config` at 100% (not gated), `cmd/vox-gateway` 91.1% |
| `make test-calling` | both type checks, `check-typed`, 19 files, **1,083 tests** (the testbed's e2e among them, not skipped); statements 100%, branches 99.53%, functions 100%, lines 100% |
| `make test-web` | tsc clean, **553 tests**; with `--coverage`: statements 98.90%, branches 93.12%, functions 98.41%, lines 99.45% (P6c's, unchanged: P12 changed no web code) |
| `pytest engine/tests` | **156 passed** (a real PostgreSQL 15; the harness in headless Chromium and against the testbed; P12's `test_a1_live.py` and the coturn and gateway-settings tests among them) |
| `pytest agent/tests` | **129 passed** |

## 3. Verified where

BUILD-GUIDE A1's done-when, item by item:

| GATE A1 asks | Staging (CT 610, real FreeSWITCH, headless Chromium, SIPp) | Tests only |
|---|---|---|
| A browser call to and from a desk phone | **Yes.** L1 (M1, 9 of 9): paired by code, connect to ready in **55 ms**; the echo answered in **279 ms** (Opus, DTLS-SRTP, the tone back, 0 lost, ICE srflx to host); browser → SIPp desk phone 201 (one INVITE, Opus on the app leg); 201 → browser (answer to 200 in **152 ms**, the desk phone's tone heard). L2 #1 | scenarios 2, 4 |
| An outside number (SIPp upstream) | **Yes.** L2 #2 (out through the upstream; a DID to 201 rings the desk phone and the browser; the site's caller ID in Remote-Party-ID) | |
| Another browser | **Yes.** L2 #3 | |
| Blind and attended transfer | **Yes**, L2 #5, with FreeSWITCH's default blind transfer. **Open:** proof 13's transfer to a premium number read as done (the engine refused it, nothing reached the upstream). Fixed in P6c (`confirm-blind-transfer`), **not yet on CT 610**: the lead's step, then proofs 5, 6 and 13 again | `transfer_test.go`, scenario 6, P7's e2e |
| Park and pick up | **Yes.** L2 #6, the slot from the gateway (after the park fix and the line's domain, BUILD-LOG 2026-12-12) | `park_test.go`, scenario 7 |
| The desk phone and the browser ringing together | **Yes**, both orders (L2 #4; `answered_elsewhere`) | scenario 2 |
| A signed-out device refused within seconds | **Yes.** L2 #7, 20 tries (sign-out to 4410, unregister and the desk phone's BYE; pass mark p95 under 5 s). The per-try times are in the lead's run, not yet copied into the docs | scenarios 9, 10; `revoke_test.go` |
| vox-api stopped, calls still work | **Yes.** L2 #8 (calls in and out; the gateway restarted while the API was down served from disk) | scenario 16 |
| Security review of the gateway and the device enrollment | **Done** (Appendix C; §15.1 signed in Appendix A) | |

The rest of L2: **#9** (where calls ring: app only, desk only, voicemail, the unreachable hang-up) pass; its ring-group and page cases are
only *recorded* by `prove-apps.sh` (A1-PLAN §9.6's open item), and what they showed is not in the docs yet (open: the lead copies it into
A1-PLAN §9.6, which §17 #20 needs); **#10** (a
page never rings an app; the gateway's 480 logged) pass; **#11** (relay through coturn over UDP, TCP and TLS) pass; **#12** (a replayed
connect, another key, a wrong host: 4401 each) pass; **#13** (a blocked class and an international number refused as on a desk phone) pass
but its transfer check (above). **Not run yet:** #14 (`limit_max` with three browsers, ICE restart after a forced drop), #15 (the web
softphone against the real gateway in headless Chromium), #16 (`install.sh --when-idle` during a call, SIGTERM's drain, `--rollback`,
`set-gateway … off`, the 200-device swarm with 8 browser calls), and **L3** (presence on CT 610: P11's eight facts to read).

**Only in tests (never on an engine, by rule):** everything about 911: D15 (an emergency call survives revocation, the grace, a drain and a
resume that leaves it out), the urgent lane (P6c: an emergency call never waits behind a transfer, a park, a hold or a slow agent), the
limits' exemption, `route()` (the generated test: no input ever refuses or delays an emergency number). Also: the 200-device scenario in one
process (about 115 KiB of heap per device), the fuzz targets, presence's stale states (P6c), and the production proposal files (a fake
engine made to look like CT 600).

**Not verified at all:** anything on CT 600 (GATE A1a); TURN behind a NAT (staging has none); TURN over TLS on 443; real phones (A3).

## 4. What is needed from Connor

- **To finish GATE A1 (the lead, on staging; Connor's OK only if a FreeSWITCH restart is needed):** P6c's gateway and the `apps` profile
  again on CT 610, proofs 5, 6, 13; proofs 14-16; L3; L2 #9's recorded ring-group and page results copied into A1-PLAN §9.6 (for §17 #20);
  CT 610's snmpd bound to 127.0.0.1 (A1-PLAN §16 names CT 610 too; ENGINE.md, "Waiting for the lead"); then `webrtc.sh restore-spike` and
  the spike containers removed (A1-PLAN §14).
- **Decisions to confirm** (A1-PLAN §17): #1 D1 (SIP over WS to an `apps` profile on 127.0.0.1); #2 D10 (desk only by not registering, app
  only by a dial string); #11 D7 (partner staff never linked); #12 D15 and D16; #13 suspended organizations keep calling; #14 the 30-day and
  7-day numbers; #15 the dependencies; #19 the 911 call-back rule; #20 pages for app-only people; #21 `set-gateway off`'s behavior. And
  one from this review: **presence across sites** (Appendix C, accepted item 2).
- **Before customers use the app** (not for the install): #9 browser 911 before A4, #10 the spend breaker (decision 17, not built).
- **GATE A1a** (DEPLOY.md, "Proposed for GATE A1a"): the public name and its certificate (#3), TURN on 443 (#4), the colo's port forwards
  (#5), the mgmtnet grant for 8782 (#6), a window for the `apps` profile (#7), ssh to CT 600 for the installers, and the go per command.

---

## Appendix A: A1-PLAN §15.1, signed

Each line with its evidence. "Staging" means proved on CT 610 in L1 or L2 (BUILD-LOG 2026-12-12, SPIKES §2f); a test name is in the repository
and ran green at P12's head (§2).

**Gateway**

| Line | Evidence |
|---|---|
| Connect: fresh single-use 32-byte nonce, 30 s; host bound from the device's own URL; P-256 only; 64-byte P1363 only (DER refused); uniform 4401; `signed_out`/4410 only after a valid signature by a tombstoned key | `internal/devauth` (100% gate): `TestANonceIsRandomSingleUseAndExpires`, `TestTheHostComesFromTheDevicesOwnURL`, `TestKeysThatAreRefused`, `TestSignaturesThatAreRefused`, `TestEverySignatureVector`, fuzz `FuzzParseSPKI`, `FuzzVerifyConnect`; `internal/session`: `TestEveryAuthenticationFailureIs4401`, `TestAKeyNotOnTheCurveIsRefused`, `TestATombstoneWithAValidSignatureIsToldToWipe`; staging L2 #12 (a replayed connect, another key, a wrong host: 4401 each) |
| Revocation checked on every request of an open session. Revocation pushed within seconds (L2 #7). An emergency call in progress survives (D15) | `revoke_test.go` (100% gate): `TestEveryRequestChecksTheRegistry`, `TestASignOutReachesAnOpenSessionAtOnce`, `TestASignOutThatLandsWhileConnectingIsCaught`, `TestThePingerSignsOutADeviceTheRegistryNoLongerHolds`, `TestAnEmergencyCallSurvivesRevocation`; scenarios 9, 10; `test_gateway_push.py::test_a_sign_out_and_an_admin_revocation_reach_the_gateway_within_the_request`; staging L2 #7 (20 tries) |
| Origin allowlist; subprotocol required; per-IP and total caps; failed-connect blocks; 10 s to connect; 64 KiB frames; message rate | `TestBeforeTheUpgrade`, `TestARequestThatIsNotAnUpgrade`, `TestOriginPatternsAreEscaped`, `TestSocketLimitsPerAddressAndOverall`, `TestTooManyFailedConnectsBlockTheAddress`, `TestNoConnectInTimeIs4408`, `TestFramesThatCloseTheSession`, `TestMessageLimits`; **P12:** `TestThePublicPortKeepsNoIdleConnection` (Appendix C, finding 1); the caps before the upgrade (20 connections per address, 1,000 in all): `TestTheListenerCapsConnectionsPerAddressAndInAll`, `TestTheListenerOverTCP`, `TestThePublicPortCapsConnectionsBeforeTheUpgrade` (finding 4) |
| Admin API: never wildcard or public; signature, skew and replay checked before the body; body cap; foreign instance refused; revision monotonic | config `TestEachRefusal` (admin listen); `internal/admin`: `TestUnsignedWronglySignedStaleFutureAndReplayedRequestsAreRefused`, `TestABodyIsReadOnlyWithACurrentSignatureForARouteAndSmall`, `TestEachRouteHasItsOwnBodyCap`, `TestAdminRequestsAreBoundedInNumberAndPutsAreReadOneAtATime`, `FuzzSignatureHeader`; `internal/registry`: `TestTheRevisionRule`, `TestEverySemanticCase`; scenario 19; vox-api `admin_url_problem` (inside addresses only) in `test_gateway_client.py` |
| Registry sealed in transit and at rest; no plaintext on disk; credentials only for lines with devices; state 0600 in 0700; keys only in LoadCredential | `TestTheSealVectors`, `TestTheStateFileHoldsNoPlaintext` (envelope as received, 0600 in 0700), `FuzzOpenRegistry`; `test_gateway_push.py::test_only_lines_with_a_device_carry_a_credential_and_the_wire_carries_only_the_seal`; `test_gateway_registry.py`; config `TestEachCredentialRefusal` and "any VOX_GATEWAY_ variable it does not know refuses to start"; `gateway/vox-gateway.service` (`LoadCredential=` only; `test_a1_gateway.py` holds the unit) |
| FreeSWITCH link loopback only; `apps` requires digest with no ACL bypass (L1/L2); no ESL; agent access limited to `live` | config `TestEachRefusal` (`FS_WS` loopback); `apps_profile.py` invariants and `test_the_render_binds_only_loopback_drops_every_bypass_and_lists_codecs_literally`, `test_verify_db_fails_on_every_unsafe_setting`; staging: `apps-profile.sh verify` and `staging-check.sh` (127.0.0.1:5190/5191 only), and every app call in L1 and L2 ran as its extension (proof 13: the extension's call class applied); no ESL import in `gateway/`; vox-agent `test_vox_agent.py::test_the_gateways_secret_reads_live_and_nothing_else`. **Open:** §12.8 item 6's probe (an unauthenticated REGISTER and INVITE answered 401/407) is not recorded in the docs |
| Outgoing INVITEs from fixed fields only; `to` and transfer targets validated; Request-URI always in the device's own domain; call ownership | scenario 4 (a `to` with `@` refused, no INVITE), scenario 8 (ownership across two devices), scenario 18 (two domains), `domain_test.go`, `TestHashIsEscapedInSIPURIs`; `sipua` builds every request from fixed fields (one choke point, A1-PLAN P6) |
| Limits with the emergency exemption (generated test); auto-answer refused | `TestTheEmergencyExemptionAcrossNumberForms`, `TestKeptIsWhatTheEmergencyRouteTakes`, `TestCallAdmission`; scenario 11 (rate limit, then 911 still reaches the fake), scenario 12 (auto-answer 480); `route.generated.test.ts` (the client); staging L2 #10 (a page: the gateway's 480 logged) |
| Logs: canary sweep; no SIP trace mode; numbers masked; status holds no secrets | scenario 21 (the canary sweep at the end of every scenario's bed), `TestRedactionCanaries`, `TestTheLineFormAndNumbers`, `TestSipgoLogsGoThroughTheRedactingLogger`; `TestServeEndToEnd` (the log holds no password, secret or key); no trace switch exists (`config.known`); `status.schema.json` and `internal/status` (counters only) |
| TURN: opaque usernames, short-lived credentials; coturn denies every peer but FreeSWITCH (L2 #11) | `internal/turn` `TestTheVector`, `TestEachCredentialIsFresh` (username `<expiry>:<random hex>`, 4 h); `test_coturn_config_denies_every_peer_but_the_media_address`, `test_coturn_install_refuses_without_the_relay_drop_line`; `staging-check.sh`'s coturn checks; staging L2 #11 (relay over UDP, TCP and TLS). **Open:** #11's "an allocation toward 10.10.0.80 refused" was not automated (prove-apps.sh names it), and TURN behind NAT is unproven (Appendix C, finding 3) |
| Unit hardening; static `-trimpath` build; `go.sum`; `govulncheck` clean or recorded | `gateway/vox-gateway.service` (systemd-analyze exposure 1.6, A1-PLAN §12.5); `gateway/scripts/build.sh` (CGO off, `-trimpath`, `-buildid=`; the same SHA-256 twice at P12's head); `go.sum` pinned; `govulncheck` clean on 2026-12-12 |

**vox-api**

| Line | Evidence |
|---|---|
| New tables have RLS from migration 0011; `gateway_push` and `engine_secret` system-only; `app_device` UPDATE limited by column | `0011_app_devices.py` (policies per table; `app_device` UPDATE on `revoked_at, revoked_reason, revoked_by_label, label` only, and only while active); `test_rls.py` (`SYSTEM_ONLY` holds `engine_secret` and `gateway_push`); `test_devices.py::test_at_the_database_a_device_never_changes_hands`, `…_a_signed_out_device_stays_signed_out`, `…_a_device_is_added_only_on_its_persons_own_line`, `…_each_person_sees_only_their_devices_and_admins_their_organizations` |
| Pairing codes: HMAC only, 15 minutes, single use under a lock (concurrency test), one live code per user, throttles, uniform 404, no API origin in the payload | `test_devices.py::test_a_code_is_used_once_under_two_requests_at_once`, `test_every_pairing_failure_is_the_same_404`, `test_a_new_code_for_the_same_user_cancels_the_earlier_one`, `test_pairing_and_code_making_are_throttled`; unit `test_a_code_is_kept_as_an_hmac_under_every_secrets_key_the_first_first`, `test_a_codes_hint_is_two_characters_and_leaves_30_bits_to_guess`; the payload is the web origin (`CORS_ORIGINS`' first), `routes/devices.pairing_link`; throttles key the real client (uvicorn `--proxy-headers`, `FORWARDED_ALLOW_IPS`) |
| Enrollment: proof of possession; unique keys; at most 10 per line; explicit links; direct members only; site reach | `test_each_enrollment_refusal_has_its_code`, `test_a_line_takes_at_most_ten_devices`, `test_a_key_enrolled_elsewhere_at_the_same_moment_is_refused_by_the_database`, `test_partner_staff_are_never_linked_and_a_link_row_does_not_make_them_so`, `test_a_line_at_a_site_the_person_does_not_reach_is_refused_and_not_listed`; unit `test_a_proof_is_a_64_byte_p1363_signature_over_exactly_the_string` |
| Every route has isolation and site-scope tests; `WHILE_SUSPENDED` holds only the two DELETE routes | `test_every_write_is_404_for_another_organization_and_strangers_and_401_without_a_token`, `test_a_plain_user_gets_403_on_every_admin_route`, `test_only_the_two_admin_delete_routes_work_while_suspended` (asserts `len(WHILE_SUSPENDED) == 2`); `test_site_scope.SITE_AWARE` and `test_tenants` list every new route |
| `engine_secret` read only inside `registry.build` through SystemSession; never in a response or log (canary) | `app/gateway/sync.py` (`secret_for`, called by `registry.build`, in a SystemSession); the device routes read only `EngineSecret.label` (`routes/devices._published`); `test_no_sip_password_key_or_code_reaches_an_answer_an_audit_row_or_a_log_line` |
| Every action audited; no key, code or secret in details; `actor_source` at most 10 characters | the same canary test and the audit assertions in `test_devices.py` (linked, enrolled, paired, made, canceled, signed out, revoked); `models.Audit.actor_source` is `String(10)`; `test_set_gateway_proves_the_secret_seals_it_and_makes_every_phone_system_due` (`instance.gateway_set`) |
| CRITICAL at 100%: `app/devices.py` and `app/gateway/registry.py`, plus the existing `deps`, `projection`, `validate`, `compile`, `fusionpbx` | `tests/check_critical.py` after `COVERAGE=1 scripts/remote-test.sh` at P12's head: every CRITICAL module at 100% (§2) |

**Client and web**

| Line | Evidence |
|---|---|
| Non-extractable key, deleted on 4410; one owning tab; no SIP credential field anywhere in the types | `src/web/webcrypto.ts` (`generateKey(…, false, ['sign'])`; a signer refuses an extractable key), `test/web/webcrypto.test.ts`, the KeyStore contract test on IndexedDB; `hub.test.ts`: "signed out by the gateway: the key is deleted and the page says so", "not recognized for a minute (4401) is never a wipe", "another tab holds the device"; `test_calling_contract.py::test_no_device_message_can_carry_a_sip_password` (every message `$def`), and the TypeScript types mirror the schema (`contract.test.ts`) |
| CSP unchanged except `connect-src` for the gateways; `microphone=(self)` only; the gateway URL checked against the build's list; no fake engine in production bundles | `git diff` of `web/nginx.conf` since before A1: only `__GATEWAY_ORIGINS__` in `connect-src` and `microphone=(self)` (Step 4 added `camera=(self)` for its scanner); the Dockerfile refuses an origin that is not `wss://host[:port]`; `hub.test.ts` ("a build without the gateway's origin … says so"), `config.ts` `GATEWAY_ORIGIN`; `scripts/smoke-stack.sh` (P10: `microphone=(self)`, the gateway in `connect-src`, no file with the fake's mark) |
| `route()` at 100% branch with the generated test | `make test-calling`'s per-file thresholds (100% lines and branches on `src/core/emergency/**`); `route.generated.test.ts` (the cross product of the enums × about 40 number forms and 10,000 seeded random strings); `route.test.ts` (no extension vox-api accepts routes as an emergency) |

**Staging hygiene**

| Line | Evidence |
|---|---|
| `staging-check.sh` before and after; the guard untouched; `uuid_kill` only; spike leftovers removed or listed | `staging-check.sh` passed before and after L1 and the agent update (31 of 31; ENGINE.md); `inet vox_guard` never touched (its file's sha256 the same; L1 moved the `apps` profile to 5190/5191 rather than touch it); **not clean: `hupall` was run once on CT 610 during L2** (a filtered one, for a test call; BUILD-LOG 2026-12-12 records it), `uuid_kill` only since; the spike's leftovers are listed in ENGINE.md, "A1 on staging", for `webrtc.sh restore-spike` after L2 |

## Appendix B: the threat model (A1-PLAN §15.2), proved

| Threat | Proof now |
|---|---|
| A stolen device keeps calling | L2 #7 (20 tries); `hub.test.ts`'s wipe on 4410; no SIP credential on any device (the contract test) |
| A replayed or relayed `connect` | the vectors in three languages; L2 #12 |
| A forged, replayed or rolled-back registry | `internal/admin` and `internal/registry` tests (signature before the body, the replay set, AEAD with instance, domain and revision, the revision rule); scenario 19 |
| Credentials read on the mgmtnet hub or the gateway's disk | `TestTheStateFileHoldsNoPlaintext`; the wire carries only the seal (`test_gateway_push.py`) |
| Cross-tenant use | scenario 18, `domain_test.go`, `unknown_call` for another device's call (scenario 8), the route walks and RLS tests |
| A colleague claims someone's extension | `test_devices.py` (explicit links by admins, direct members only, audited) |
| Pairing-code guessing or theft | the throttle and concurrency tests; 40-bit codes, 15 minutes, single use |
| Toll fraud through the app | scenario 4; L2 #13 (a blocked class and an international number refused as on a desk phone). **The spend breaker is not built** (decision 17; §17 #10) |
| A compromised gateway host | review (Appendix C): it holds credentials only for app lines on its instance; no ESL; no database; agent access `live` only; `apps` cannot be reconfigured from vox-api (D2) |
| A compromised vox-api pushes a device with an attacker's key | inherent (A1-PLAN §15.2); every registry change follows an audited row change; the sweep logs devices vox-api does not hold |
| coturn as a relay into the colo LAN | `staging-check.sh` and the installer's refusals; L2 #11's relay calls. The allocation toward 10.10.0.80 was not automated (named in `prove-apps.sh`) |
| DoS on the gateway or FreeSWITCH | scenarios 11, 20; the session limits' tests; **P12:** no idle connection on the public port, and at most 20 connections per address and 1,000 in all before their upgrade (Appendix C, findings 1 and 4); REGISTER pacing (scenario 14) |
| Anything blocking 911 | `route.generated.test.ts`; scenarios 10, 11, 15; P6c's urgent lane (`urgent_test.go`, scenario 23); 911 never dialed on an engine |
| XSS using the browser's key | CSP `script-src 'self'` (unchanged), the key non-extractable; review |

## Appendix C: P12's security review of the A1 diff

**Scope:** the gateway (every package under `gateway/internal`, `cmd/vox-gateway`, the unit and the installer), devauth, the registry push
and seal on both sides (`app/gateway/`, `internal/registry`, `internal/admin`), the enrollment and pairing routes and migration 0011's RLS
and grants, the softphone's storage (IndexedDB) and CSP (`web/nginx.conf`, the Dockerfile, `config.ts`), the harness's secret handling
(`engine/staging/a1/device.mjs`, `prove-apps.sh`, the seed), coturn and the firewall lines, and the path to production (§16). Each package
had two independent reviews when it was built; this pass looked for what falls between them.

**Fixed (each with a test that fails on the code before it):**
1. **The gateway's public port kept idle connections** (`cmd/vox-gateway/serve.go`). The hub's caps per address and in all apply only once
   a socket is upgraded. A request that is not an upgrade (a 404, a 400 for a missing subprotocol) left its connection open with HTTP
   keep-alive and no idle timeout, so anyone could hold such connections until the gateway ran out of file descriptors (`LimitNOFILE`) or
   memory (`MemoryMax`), and no new device could connect. Now every answer that is not an upgrade closes its connection (a 101 keeps
   `Connection: Upgrade`; net/http handles a protocol switch apart). `TestThePublicPortKeepsNoIdleConnection`.
2. **A public name that no device could sign for passed `-check`** (`internal/config`). `url.Parse` takes hosts such as `<gw.example>` or
   `gw_1.example` and ports 0 or 65536, so a mistyped (or placeholder) `VOX_GATEWAY_PUBLIC_NAMES` started a gateway that answered every
   connect 4401. A name is now a DNS name or an IP address with a port of 1-65535. Six refusal rows in `TestEachRefusal`. (With item 7
   below, `engine/live/vox-gateway-live.env` is refused until every placeholder is filled.)
3. **TURN behind CT 600's NAT (a production design gap; staging has no NAT).** In production the `apps` profile's candidate ACL is
   `wan.auto` and FreeSWITCH's SDP names its public address. coturn as installed reports its relayed address as 10.10.0.21, which
   `wan.auto` refuses, so a relay-only device would fail; and the peer a device asks for is the public address, which coturn refused. Simply
   allowing it would send coturn's packets out to the colo router and back, past the relay drop line (which matches only over `lo`), to any
   port the router forwards. Now `engine/coturn/install.sh --external-ip <public ip>` reports the public relayed address and allows the
   public peer, and refuses to install unless a nat OUTPUT line (`photonvox-a1-turn-local`, live and saved) delivers UDP for the public
   address on the host itself, where the drop line sees it; `engine/live/a1-firewall.sh apply <public ip>` writes it. Tests:
   `test_coturn_config_behind_nat_…`, `test_coturn_install_behind_nat_needs_the_local_delivery_line`,
   `test_the_proposal_files_fit_together_coturn_installs_behind_nat_after_the_live_firewall`. **Unproven on a real NAT:** DEPLOY.md's step
   A9 proves it with relay-only calls before anyone but the proof's devices enrolls. (Items 5 and 6 below changed the line into two.)

**Fixed after a review of P12 itself (2026-12-12)**, each with a test that fails on the code before it:
4. **The public port still had no cap before the upgrade** (`cmd/vox-gateway/serve.go`). Without keep-alive a connection closes after one
   answer, but each TLS connection could still wait up to `ReadHeaderTimeout` (10 s) for its handshake and request, with no limit on how
   many: the review's probe held 5,000 silent connections from one address (about 11.7 KB each), so one host could pass `MemoryMax=256M` or
   `LimitNOFILE`, and five OOM kills in 300 s leave the unit stopped. `limits.Listener` now closes a connection at accept, before its
   handshake, when its address (an IPv6 /64) holds 20 that have not upgraded or all addresses together 1,000; a connection gives its place
   back when it closes or upgrades. `TestThePublicPortCapsConnectionsBeforeTheUpgrade` (fails without the listener, and without the
   upgrade's release), `TestTheListenerCapsConnectionsPerAddressAndInAll`, `TestTheListenerOverTCP`.
5. **`a1-firewall.sh apply` without the public address removed coturn's nat line** (live and saved, exit 0) while coturn ran with
   `--external-ip`, reopening finding 3's hairpin. `apply` now refuses any address but the one `/etc/turnserver.conf`'s `external-ip`
   names, and `check` and `a1-check.sh` say whether coturn's nat lines are live. `test_the_proposal_files_fit_together_…` (a bare apply
   and another address, refused, the lines kept).
6. **The nat line matched every UDP packet the host sent to its public address**, FreeSWITCH's SIP and media to anything there included;
   and `undo` left the `*nat` table it had made in rules.v4, which boot's `iptables-restore` would then flush. Now two lines, from coturn's
   relay ports and from FreeSWITCH's RTP range to the relay ports (`install.sh --external-ip` checks both); a table `apply` makes carries a
   marker and goes with its last line. `test_the_live_firewalls_nat_lines_touch_only_what_coturn_and_freeswitch_exchange`,
   `…_go_into_a_nat_table_already_there_and_undo_leaves_it`, and rules.v4 after `undo` equal to the file before.
7. **STUN and TURN URLs took any printable text** (`internal/config`), so the live settings with only the instance id and the public name's
   own line filled passed `-check` and handed devices `<…>` servers; and a public name with a port like `08443`, or a host whose last label
   is a number (`1.2.3`, `010.010.000.060`), passed though a browser reads it otherwise. URLs are now `stun[s]:host[:port]` and
   `turn[s]:host[:port][?transport=udp|tcp]` with a public name's rules for the host; such names are refused. New rows in `TestEachRefusal`;
   `test_the_live_settings_are_refused_until_their_placeholders_are_filled_then_pass` (half filled, refused).
8. **DEPLOY.md's GATE A1a steps:** the TURN sequence contradicted itself (A9 asked for empty TURN URLs during a proof that needs them,
   through an installer that cannot change them): the servers are now set from A4, proved first in A9, and taken out by hand (with the
   command) if the proof fails; HUEPC's test calls now end each window step that touches the engine (A1-A3, A5, A6), with 933 once at the
   end; A7 says it upgrades the agent to 0.5.0, with a backup, the expected version and an undo that restores it.
9. **Evidence stated too strongly here and in A1-PLAN §15.1:** the digest line's open part (§12.8 item 6's probe) is marked; L2 #9's
   ring-group and page cases are called recorded, not passed; the build SHA names its commit; CT 610's snmpd is listed for the lead.

**Accepted or open (not changed by P12; for the lead or Connor where marked):**
1. **Unauthenticated sockets before `connect`** count against `VOX_GATEWAY_MAX_SESSIONS` for up to 10 s each, and a socket that sends
   nothing is closed 4408 without counting as a failed connect. With 30 upgrades a minute per address (an IPv6 /64), one address holds
   about 5 at a time; filling 5,000 takes about 1,000 addresses or /64s. A distributed attack on the app only (desk phones never depend on
   the gateway). Open for a shared edge (R2); counting 4408 as a failure would be a small step if wanted. (Before the upgrade, item 4's
   caps hold: 50 addresses, 20 connections each, can keep new devices out while they keep reopening them (each is held at most 10 s), but
   nothing already connected is touched and the gateway stays within its memory.)
2. **Presence across sites (P11's open item; for Connor).** Every device in a domain is sent every extension's state (the extension number
   and available/ringing/on a call/offline; never a name or a caller), while names come only from `GET /me/directory`, which a site-limited
   person sees for their sites only. Accepted for A1: it is the organization's own phone system, and a desk phone's BLF keys see the same
   on FusionPBX. Filtering by site would need sites in the registry.
3. **Staging's SIPp desk-phone passwords go on SIPp's command line** (`-ap` in `prove-apps.sh` and `lib.sh`, the house pattern since Step
   3): visible in `ps` on the runner and in the container's arguments on LXC 800 while a call runs. Fictional staging extensions; never
   production. Accepted; an `-inf` file would remove it if wanted.
4. **Pairing timing.** A code that exists does more work (a row lock, the published read) than one that does not, so response time hints
   at existence. With 2^40 codes, 15 minutes, 10 tries a minute per address and 600 host-wide, accepted.
5. **Proxy variables.** vox-api's httpx client and the gateway's agent client would honor `HTTP_PROXY` in their environment; neither
   environment sets one, and the gateway refuses unknown `VOX_GATEWAY_` variables only. Noted.
6. Already open in the plan, unchanged: no total deadline on vox-api's requests to a gateway (P3); a direct grant that becomes a partner
   grant keeps its links until an admin unlinks (P3); the spend breaker (§17 #10); browser 911 in production before A4 (§17 #9); the
   testbed lists no browser origin (P9b).

**Checked and found sound** (beyond the per-package reviews): the nonce is single use and expires; DER and other curves are refused; the
connect host comes from the device's own URL; 4410 only after a valid signature by a tombstoned key, 4401 otherwise and never a wipe; the
admin API judges the header, the nonce and the route before reading any body, caps bodies per route, serves at most 16 at once and reads
PUTs one at a time; the seal binds instance, domain and revision, the envelope is kept as received (0600 in 0700); every request and every
ping re-reads the registry; SIP requests are built from fixed fields and the Request-URI's domain is the line's; logs redact by key and by
content and mask numbers; TURN usernames name no device or organization; migration 0011's policies and column grants hold what §8.1 asks;
the device routes read only `engine_secret`'s labels; the throttles see the real client behind the proxy; the browser's key is
non-extractable and wiped only on 4410; the CSP changed only in `connect-src`; a gateway origin outside the build's list is never dialed;
the harness takes codes and tokens on standard input, keeps files 0600 in 0700, trusts staging's certificates by SPKI pin only, and
refuses to dial an emergency, 933, 988, 112 or N11 number.
