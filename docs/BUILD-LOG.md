# PhotonVox: build log

Dated notes, kept for their reasoning. They describe what was true and decided on their date, not necessarily what is true now
(ARCHITECTURE.md is the current design).

## 2026-11-13: planning pass (design only)

- Repo created with `docs/ARCHITECTURE.md` (revision 1), `docs/BUILD-GUIDE.md` and this log. Nothing built, nothing deployed.
- Sources read: `photon-suite/ARCHITECTURE.md` and `OPERATIONS.md`; `photon/docs/fusionpbx-integration.md` and PhotonConsole's PBX code
  (`api/app/pbx.py`, `pollers/fusionpbx.py`, `api/routes/pbx.py`, `ops/fusionpbx-shim/`, the provisioning and resale sections of its
  ARCHITECTURE.md); `photonguard/docs/ARCHITECTURE.md` and `BUILD-GUIDE.md` (as the model for this plan's shape); `photonid/docs/DIRECTORY.md`
  and the directory's `app/catalogue.py` (which already lists `vox` as "coming", with the notice address `https://api.vox.photonind.com/directory/v1/notify`);
  `photonedge/docs/ARCHITECTURE.md` §1–6.
- **The live engine was not read.** No SSH to `py`, LXC 600 or any production host, by instruction. Every fact about it here comes from the
  documents above (dated September and October 2026); everything else is a question in ARCHITECTURE §22.
- Main recommendation: keep FreeSWITCH + FusionPBX as the engine and build PhotonVox as the product layer around it (ARCHITECTURE §3), with one
  adapter as the only code that knows FusionPBX, so replacing it later stays possible.
- Things noticed while reading that matter later:
  - PhotonConsole matches calls to trunks by the bridge string and the carrier's source address because the CDR has no gateway column; the
    same will be needed for rating.
  - Both configured gateways live in the default domain, not the customer's; VoIP.ms was failing in September and may be unused.
  - FusionPBX returns text as `bytea` through psycopg; PhotonConsole decodes every value (`_text`). The adapter must too.
  - An inbound number needs a `v_destinations` row consistent with its dial plan; a mismatch silently drops calls (found live 2026-09-15).
  - LXC 601 (`kamailio`, stopped) and a `kamailio_ro` database role from `10.10.0.22` exist; their purpose is unknown.
- Decisions and questions are waiting for Connor (top of ARCHITECTURE.md and §22). Proposed edits to the suite documents are in ARCHITECTURE §23
  and were not applied.

## 2026-11-13: revision 2 (Connor's product direction)

- Connor's direction, twice the same day: PhotonVox is a UI for integrators to deploy phone systems extremely fast, tightly integrated with
  Photon's FusionPBX instance(s) and Grandstream GDMS, with one monitoring pane and barcode enrollment; routing, trunks and caller ID are
  abstracted away; Photon (through HTC and later upstreams) is the primary trunking provider and partners may bring their own trunks.
- ARCHITECTURE.md rewritten as revision 2 and BUILD-GUIDE.md rebuilt around a first release (R1): the builder (document of outcomes, compiler,
  templates, bulk import), several instances, Photon trunking with locked 911, GDMS, barcode enrollment, the monitoring pane and the
  PhotonConsole feed, toll-fraud defaults. Texting, chat and the mobile softphone moved to R3; partner trunks, the takeover of live customers,
  the DC10 standby, the browser softphone, B2 storage and metering to R2. Telnyx is no longer recommended: HTC stays primary, other upstreams
  only for known gaps (questions in §22).
- **GDMS API, how it was read:** the knowledge-base article (updated 2024-03-15) covers only tokens, organization and site lists, device add
  and tasks. The full reference at `doc.grandstream.dev/GDMS-API/EN/` is an apiDoc site that renders with JavaScript; its data file
  (`api_data.js`, about 1 MB) was downloaded into the session scratchpad and parsed (never executed) to list every endpoint with its
  parameters and responses. Versions: v1.0.0 (2019-10-18), v1.1.0 (2020-12-05). Findings in ARCHITECTURE §12. Two that shaped decisions:
  **organizations cannot be created through the API** (decision 11: one organization per environment, sites nested by the API), and **push
  callbacks show no signature** (treated as notices and confirmed by a pull). Nothing was called: there is no API account.
- No Step 0 code had been written when the direction arrived (the session was still reading PhotonGuard's templates), so the pause point is
  the plan commit itself.

## 2026-11-13: Step 0.1, 0.3, 0.4, 0.5 (the parts that hold under any answer)

- **API** (`api/`): PhotonGuard's shape, adapted. The directory copy (organizations, sites, people, access) kept by notify-then-pull with the
  reference client vendored from photonid at `bae1afd` (the client files are unchanged since `585bf6d`; checksums pinned by a test). The role
  catalog is ARCHITECTURE §7 (owner, admin, user) in one table (`app/roles.py`): decision 15 is not answered yet, and if Connor changes the roles
  only that table and its tests change. Authorization by role and site scope with the directory's "strongest entry at a site" rule; row-level
  security with the owner / `vox_app` / `vox_system` split from the first migration; audit log; `/me`, an organization's sites and members
  (partner staff shown as "Partner support"), platform views of organizations and the directory copy; the worker (pull, publish roles,
  heartbeat). `/healthz` has no dependencies and `/readyz` checks the database (suite OPERATIONS §2.5).
- **Tests:** 204 on LXC 800 (`scripts/remote-test.sh`, project `photonvox-test`), 100% line and branch coverage, every critical module at
  100%. The directory's World has an integrator (partner technician, admin of two customers through the partner grant) from the start.
  Found while doing it: FastAPI 0.143 nests included routers in `app.routes`, so the "every tenant route is isolated" test lists routes from the
  OpenAPI schema instead.
- **Web** (`web/`, dev port 5183): the photon-ui shell vendored by its own sync script; PhotonID sign-in (copied from PhotonGuard); the
  integrator's navigation (Customers first when someone works on several customers or through a partner; Overview, Users, Phones, Numbers, Call
  flows, Sites, Monitor; "My phone" for a user); Settings (Team, Templates, Alerts, PhotonConsole connection, Audit log) and Platform
  (Organizations, Instances, Upstreams, GDMS, Number stock) hubs. Pages not built say so and name their step. 109 tests; coverage above
  PhotonGuard's ratchet. Every page screenshotted at the three sizes and looked at; one fix from that review (a person invited without a name
  showed a blank title on the Team page). photon-ui has no phone icon: Phones uses the "screens" icon until one is added there.
- **Compose and smoke** (`docker-compose.yml`, `scripts/smoke-stack.sh`): db, one-shot migrate, api (read-only root, all capabilities dropped,
  unprivileged), worker. Smoke on LXC 800 as project `photonvox-smoke`: migration exited 0, all services healthy, `/me` without a token 401.
  The first run failed because the database is addressed by container name and the smoke project's name differs; `DB_HOST` now sets it.
  Everything the smoke run makes is removed by it.
- **LXC 800 left clean:** no PhotonVox containers, volumes, networks or folders; the test image was removed at the end of the session (the next
  `remote-test.sh` rebuilds it, a few minutes).
- **Next, and what blocks it:** 0.2 (the inventory script) can be written without anyone; 0.6 (the staging instance) needs GATE 0a, and the GDMS,
  zero-touch and barcode spikes need GATES 0c and 0d (BUILD-GUIDE §9). Everything after Step 0 waits for Connor's answers to the decisions.

## 2026-11-13: the PhotonVox app (design; phase A)

- Connor's direction: a custom, branded PhotonVox softphone app as its own phase (Teams Phone falls short for mobile-first and softphone-first
  clients; desk-phone customers should get a branded companion). ARCHITECTURE §18a and decisions 20–28; BUILD-GUIDE phase A (A0–A5) with gates.
- The main choice, **WebRTC with PhotonVox's own signaling through a gateway beside FreeSWITCH, instead of a native SIP stack**: it shares one
  engine with the browser softphone, avoids PJSIP's and liblinphone's GPL-or-commercial licenses (GPL is impractical through the App Store), and
  keeps SIP passwords off devices (the gateway registers each device to its extension). It also makes the gateway the natural push sender,
  so RFC 8599 through Kamailio is not needed.
- Checked on the web (2026-11-13): Apple's guideline 4.2.6 (template apps only when submitted by the content's provider) and 4.3, from secondary
  sources (Apple's own page was not reached); Xcode Cloud's 25 included hours a month (Apple's announcement); Google Play's 14-day,
  12-tester closed test for new personal accounts (Google's help page; the organization-account exemption only from third-party guides, marked
  "to confirm" in §18a).
- Replaced: revision 1's "white-label softphone first", R2's separate browser softphone and R3's mobile softphone. Six new questions for
  Connor (§22, 13–18).

## 2026-11-13: decisions answered; decision 23 revised

- Connor approved decisions 1–28 as recommended ("Everything else looks quite good"), except 23. ARCHITECTURE's decision table is now marked
  decided; the BUILD-GUIDE no longer waits on them, only on its resource gates.
- Decision 23 as decided: on any device with cellular service, 911 dialed in the app is always handed to the phone's own dialer (Connor prefers
  the native handoff: the cellular network locates the handset). Devices without cellular (desktops, Wi-Fi-only tablets, phones with no
  service) place 911 over PhotonVox with an automatic location (site match by Wi-Fi access point, network, public IP or geofence; else OS
  location through a 911 provider; ask only when that fails, once per place; an ECRC last). "We cannot constantly ask the user where they are."
- Designed but not verified (spike A0, real devices): iOS's confirmation for `tel:911` from an app, an iPhone's behavior in airplane mode, the
  call-time location read from the background, what the call observer reports. Android's `ACTION_DIAL` for emergency numbers is from Android's
  documentation. 911 provider candidates (Bandwidth, Intrado, RedSky, Comtech) are named for research, not checked.

## 2026-11-13: Step 0.2 (inventory scripts) and the app's 911 test plan

- **Step 0.2:** `scripts/inventory/engine.sh` (inside the FusionPBX container) and `host.sh` (on the Proxmox host), read-only, counts and
  categories only; written and tested here, **not run** (Connor runs them or approves each run). Every table, column and app uuid in the SQL was
  checked against FusionPBX's own schema definitions (`app_config.php`, master, 5.7), which also confirmed the three dial-plan app uuids the
  design had marked "to confirm" and showed that `software::version()` moved to `core/software/` in newer releases. The FreeSWITCH output
  parsers are tested against sample output under `mawk`, which is Debian's default awk and refused one variable name gawk would accept. The SQL
  itself has not run against a real FusionPBX.
- **The app's 911 test plan** (Connor): ARCHITECTURE §18a part 4 (six layers: the `route()` decision function at 100% branch coverage; a test
  emergency number in test builds only, proven by the caller ID that arrives and kept out of release builds by a build check; 933 per carrier;
  a real-device matrix split between a device farm and Photon's own phones; a yearly live 911 test arranged with the PSAP, with its runbook;
  production events for every emergency dial, with no location or content). BUILD-GUIDE A3, A4 and A5 and gates A4b and A5b follow.
- One change of design it brought: **933 now follows 911's path** (handed to the cellular dialer on phones), so a carrier's 933 read-back can be
  tested through the app. Earlier the same day 933 was never handed off.
- Stopped here: the next BUILD-GUIDE item, Step 0.6 (the staging instance), needs GATE 0a (a staging container in the colo), and the spikes after
  it need the GDMS key and phones (GATES 0c, 0d). Running the inventory needs Connor (GATE 0b).

## 2026-11-13: the inventory, read

- Connor approved the run; the operator reviewed both scripts and ran them read-only, with no errors. Findings (counts only) in ARCHITECTURE
  §17a and `docs/ENGINE.md`; the reports stay out of git. The most serious: **no Proxmox backup of the engine** (only an in-container backup on
  the same disk); 1 of 5 numbers drops its calls (no dial plan); 10 of 10 extensions without a call class and 6 short voicemail PINs (no
  international calls in 90 days, so the defaults cost the customer nothing); both carrier gateways live in the test domain. The fixes are being
  raised with Connor by the operator; none are written here.
- Small faults in my own scripts, shown by the real run and fixed: the FusionPBX version had "unknown" appended (a `grep` over two paths, one
  missing, failed under `pipefail`); the git line printed empty; two registrations' transport was not recognized (`UDP-NAT` style); the SIP
  profiles printed their call count, not their state; the provisioning settings printed hundreds of model-specific lines (now only the ones that
  matter). Added for a second run: a rough classification of what the enabled outbound routes' patterns allow (international, premium, North
  American), without printing the patterns.
- Connor's rule for staging, written into Step 0.6, the house rules and §16: no carrier gateways, never the HTC trunk, outbound SIP blocked.

## 2026-11-13: Step 3's pure core, ahead of order (the document, validation, the compiler)

- Built while the staging container waits for Connor's approval, because it needs no resources: `app/document/model.py` (the phone-system
  document of ARCHITECTURE §8 as strict models; `contract/phone-system/schema.json` generated from it, with a small-office sample),
  `app/document/validate.py` (every problem by path: dangling references, 911 prerequisites (a validated emergency location and a held emergency
  number per site), caller ID and direct numbers only from held numbers, reserved and prefix-colliding extensions, loops of automatic forwards),
  and `app/compiler/` (the document to an **engine plan**: extensions with caller IDs, emergency caller IDs and call classes; voicemail, ring
  groups, menus, time conditions, inbound numbers; outbound routes per class in the instance's upstream order; the locked emergency route first).
- **The compiler stops at an engine plan, not FusionPBX rows**: how each object is written to FusionPBX is the write-path spike's question
  (Step 0.7, on staging). The adapter will map the plan to rows.
- Choices made here (say if any is wrong): 911 and 933 match with or without any site's outside-line prefix (over-matching 911 is the safe side);
  988, 711, 211, 311, 511 and 811 are always allowed and 411 is not (it costs money); premium 900 and 976 match no route at all; the high-cost
  North American area codes are off unless an owner switches one on like a country ("1876"); a 911 call shows the site's emergency number even
  for a user who shows a direct line; shared voicemail boxes are separate from users' own; every user gets a voicemail box.
- Tests: 275 on LXC 800, 100% line and branch coverage, with `validate.py`, `compile.py` and `classes.py` added to the critical modules. The
  golden plan for the sample was read line by line before it was frozen.

## 2026-11-13: the second inventory run (outbound routes)

- Run by the operator, read-only, no errors (report outside git). The customer has 2 enabled outbound routes: at least one allows international
  (011 or +), North American numbers are covered, none names 900 or 976. With no call class on any extension, **international dialing is open
  from every extension** on the live system. Recorded in ARCHITECTURE §17a. The operator is raising the fix with Connor; nothing is written here.
- Limit of the classification, recorded with it: it only notices patterns that name 900 or 976. A broad North American pattern would also let
  premium 900 numbers and the high-cost Caribbean area codes through, so whether those are open is unknown until someone reads the two patterns.

## 2026-11-13: the staging container, first build (not usable yet)

- Connor created `vox-staging` (Proxmox CT 610, 10.10.0.60, Debian 12, 2 cores, 2 GB, 10 GB) with his nftables guard (`inet vox_guard`: nothing
  to the HTC trunk's network, no new SIP to public addresses). Rules: no carrier gateways, no public port forward, no production gateway or trunk
  credentials, `--no-install-recommends`.
- `engine/staging/build.sh`: the FusionPBX install script at the revision in use when production was installed (`1d4100b`), with production's
  versions pinned (FusionPBX at its last 5.5.12 commit, FreeSWITCH tag v1.11.1, sofia-sip 1.13.17, libks, spandsp and FusionPBX's optional apps as
  of 2026-07-31), no recommended packages, the install script's own later fix for unprivileged containers, and the admin password kept out of
  the log. Recorded in `docs/ENGINE.md`.
- First build (12 minutes): versions as planned (FreeSWITCH's build string is production's exactly); guard unchanged; no gateways. **Not usable:**
  my script set a private umask around the whole install instead of only the password file, so 18,540 files the install created are readable by
  their owner only, and FreeSWITCH cannot read FusionPBX's config (no SIP profiles load). Fixed in the script; it now also refuses to run on a
  container that already has an install, and restarts fail2ban at the end (it failed on a missing `auth.log`). **Needs Connor: reset CT 610 to
  fresh Debian 12** (a snapshot of the fresh container first would make the "rebuilt once" check in Step 0's done-when a rollback away).
- `scripts/staging-check.sh` (Step 0.6's check, run from the runner): the guard's rules are present, no gateway exists in FusionPBX or
  FreeSWITCH but the SIPp upstream, an INVITE from FreeSWITCH to a public documentation address is dropped by the guard (its counter moves), and
  a packet to the HTC trunk's network is dropped before leaving the container. Not run yet: it needs FreeSWITCH's profiles.
- Live engine, from the operator (done on production today, not by me): the number whose calls dropped was removed; the VoIP.ms gateway and its
  disabled route were removed; a nightly Proxmox backup of CT 600 now runs (02:15, local storage, keep 3). **Every production outbound route is
  North American only**: the second run's "international" was the inventory script counting the `\+1` of a North American pattern. Fixed: a
  route counts as international only for `011` or a literal `+` not followed by `1`. Connor keeps voicemail PINs at 4 digits: §15 and the
  inventory's PIN check now use 4. ARCHITECTURE §17a updated; whether the North American patterns exclude 900 and the high-cost Caribbean area
  codes is still open (§22).

## 2026-11-13: staging is up (second build)

- Connor reset CT 610 to fresh Debian 12 (same address, key and guard) and saved the fresh state as a vzdump on `py`'s local storage, restorable
  on request (the directory storage has no snapshots).
- The fixed `build.sh` ran in 8 minutes, no errors: FreeSWITCH reports production's exact build, FusionPBX 5.5.12, PHP 8.2, PostgreSQL 18.7;
  every service running, fail2ban included; the internal and external SIP profiles up; no gateway; the guard unchanged. Details in
  `docs/ENGINE.md`.
- `scripts/staging-check.sh` passes all 7 checks (after one fix: FreeSWITCH's gateway table header had been read as a gateway). The INVITE to a
  public address and the packet to the HTC trunk's network were both counted by the guard's drop rules.
- Live engine: the CT 600 backups are now copied nightly to the NAS (01:30 Pacific, 30 days, zstd-checked), so they leave the node; ARCHITECTURE
  §17a updated. What remains of §16's Stage 1 is the restore drill onto staging (Step 2).

## 2026-11-13: Step 0.7, the engine write path (SPIKES §1)

- **SIPp upstream** on LXC 800: `sipp/` (image `photonvox-sipp:3.6.1`, SIPp 3.6.1 from Debian 12; scenarios for the upstream, a registering
  phone, an answering phone, a call, a call that presses a key by SIP INFO) and `scripts/sipp.sh` (named, labeled containers removed on exit,
  logs in `/root/vox-test/sipp`; no global prune). A gateway `sipp-upstream` (10.10.0.80) on staging; `staging-check.sh` now matches
  FreeSWITCH's uuid-named gateways and was proven to fail on a stray one.
- **Every object written by FusionPBX's own pages** (driven in headless Chromium, `engine/spike/page.mjs`) and diffed table by table
  (`engine/spike/snapshot.py`), each proven by a SIPp call: domain, gateway, the upstream's address in the providers list, extensions with
  voicemail, outbound routes (national and 911), inbound numbers, ring group, IVR menu, time condition.
- **The same phone system written straight into the database** (`engine/spike/direct.py`), the domain seeded by FusionPBX's own
  `upgrade.php --defaults`, the cache cleared key by key: `engine/spike/prove.sh` passes 20 of 20 (calls out with the outbound and the emergency
  caller ID, a call refused by its call class, numbers in, ring group, menu with a key press, closed hours). Decision taken by the spike: the
  adapter writes the database directly; FusionPBX 5.5.12 has no write API.
- Traps recorded in SPIKES §1b–§1c: unanchored call-class matching (`national` matches `international-44`), FreeSWITCH reads only
  `dialplan_xml`, file cache entries never expire, inbound numbers need a destination row and dial plan describing the same number, the
  providers list also applies to the internal profile, the domain page leaves 72 empty dial plan rows, eavesdrop and intercept enabled by
  default, caller ID in `Remote-Party-ID` (HTC: which header?).
- A FusionPBX source study (outside git, in the scratchpad) supports the findings.
- LXC 800: no containers or logs left; the image stays (121 MB, about 30 MB unique) for the engine tests; 12.9 GB free.
- From Connor: the live engine's new block route (premium, NXX 976, 21 high-cost Caribbean area codes) recorded in ARCHITECTURE §17a; the
  **Call blocking** design added as ARCHITECTURE §15a with **proposed decision 29**, and in BUILD-GUIDE Steps 2 and 3 and the R2 table.

## 2026-11-13: Step 3, the adapter (and decision 29 decided)

- Decision 29 (call blocking) marked decided by Connor, 2026-11-13.
- **The compiler:** the document gains `calling.blocking` (categories let through, numbers and prefixes to block, North American numbers let
  through) and `features` (eavesdrop, intercept: off by default). Photon's default list is `app/compiler/blocking.py` (version 2026-11-13); the
  plan's second route, right after 911, is the locked block route (premium, high-cost North American codes, satellite, international not
  switched on, and the organization's own list). High-cost codes moved out of the national pattern into the block route, so a number can be
  let through; premium stays out of national as a second line and can only be let through by Photon staff. The contract schema was
  regenerated; the golden plan reviewed and refrozen.
- **The adapter** (`app/engine/`): `fusionpbx.py` builds every row and dial plan (critical module, 100% branch coverage), `writer.py` upserts
  and removes in one transaction, scoped to the domain, `upstreams.py` writes the instance's gateways and providers entries, `publish.py` puts
  the steps in order, `agent.py` is what vox-agent will offer. Spike fixes in it: **call classes matched anchored**, **eavesdrop and intercept
  switched off** in each domain, one `call_direction-outbound` per domain, the emergency route showing the emergency caller ID.
- **Proven:** the writer against a FusionPBX-shaped database on LXC 800 (11 tests: first publish, republish keeping secrets and what phone
  users set, removal, scoping, features, upstreams); on staging, `engine/staging/prove-publish.sh` passes 55 checks with SIPp: national calls
  with the direct number, the outside-line prefix, 911/9911/933 with the site's emergency number, 988; premium, high-cost, listed,
  international and satellite numbers refused with nothing reaching the upstream, a let-through number allowed; the main number in all three
  carrier forms, the menu and its key, the group, open and closed hours in the site's time zone, unreachable users hung up or sent to voicemail;
  an unchanged republish writes nothing new and keeps passwords; a reduced publish removes what left; the spike's domain untouched.
- Staging: the adapter's database role created (GATE 3a's staging part); the spike's direct-write domain removed. The full suite: 337 API tests
  at 100% coverage, the critical-module check including the new modules, web and parsers green.
- `scripts/remote-test.sh` now uses `/root/vox-test/suite`, so it no longer deletes the SIPp files beside it.
- Found (SPIKES §1f): FusionPBX's database is SQL_ASCII (the adapter connects with a UTF-8 client encoding); no text-to-speech module, so menus
  stay silent until recordings (a Step 3 decision); FreeSWITCH follows the `timezone` variable for hours, as proven.

## 2026-11-13: Step 3, publishing for real (check, versions, undo, hand edits, records) and Connor's answers

- **Decisions 30 and 31** recorded from Connor's answers: text-to-speech greetings generated at publish and stored, recorded greetings
  overriding (provider comparison in ARCHITECTURE §8a: Google Chirp 3 HD recommended, Azure Neural runner-up, Telnyx if one vendor matters
  more; a listening test decides); 911 addresses held per number with carrier requests to Hickory, numbers unconfirmed until Hickory confirms
  (§11a). Postmark: already on the paid tier.
- **PhotonVox's records** (migration 0002): `pbx_instance`, `phone_system` (one per organization, its draft), `phone_system_version`,
  `engine_object` (what the running version wrote), `engine_secret` (sealed SIP passwords and PINs; no policy for the API's role),
  `emergency_location` (validated by Photon staff in R1), `emergency_number` and `carrier_request` (decision 31). `SECRETS_KEY` (Fernet).
- **Publishing** (`app/engine/service.py`, run by the worker): compile, write, record, then the **post-publish check**: a synthetic loopback
  call per inbound number (stopped by a PhotonVox dial plan at its first stop in the domain, so no phone rings) and through the route
  selection of 911 and 933 with and without the outside prefix, plus a premium number that must be blocked. A route's bridges sit behind a
  condition every real call passes; a synthetic call logs the route, its gateways and the number it would send instead. A failed write or
  check fails the version and publishes the previous ready version again (or removes what a first publish wrote).
- **Versions and undo** (restore is a new version with an earlier document), **hand edits** (the engine compared with the running version:
  changed columns, missing rows, switched-on features, objects added by hand listed and left alone; the next publish puts PhotonVox's back).
- **The API:** the phone system and its draft (saved with problems, published only without), publish, versions, restore, **templates**
  (small office, front-desk menu; Connor names Photon's first ones), **bulk import** (pasted rows, header or not, each row's problems in
  words, into a ring group), sites' emergency addresses; Platform: instances (logins sealed), the address queue, carrier requests (emailed by
  the worker through Postmark when Hickory's address is set; staff record ticket numbers and Hickory's answer).
- **A serious bug caught on staging, before anything left it:** moving the bridges into the synthetic gate's own condition made FreeSWITCH
  send a literal `$1` (a capture belongs to the condition it sits in), for every outbound call, 911 included. The 911 call proofs had checked
  the caller ID but not the dialed number. Fixed (the number to send is set in the matching condition), and both the call proofs and the
  post-publish check now verify the number sent.
- Proven: 66 checks on staging (`engine/staging/prove-publish.sh`: calls, the check passing, a number broken by hand making its check fail and
  a republish repairing it, hand edits found and put back); the API suite on LXC 800 at 100% line and branch coverage with `emergency.py`
  added to the critical modules.
- **The web app:** the Overview shows the phone system's state, its problems, hand edits, the numbers' 911 state with the carrier, and its
  versions with each check's result (failed test calls in words) and "go back to version N"; the setup wizard (site and 911 address, main
  number and template, people pasted and reviewed row by row); Users with bulk import into a ring group; Platform → 911 for staff (addresses
  to check, requests to carriers with the email text, "sent by hand" with a ticket number, the carrier's answer). 121 web tests; screenshots
  of the new pages at the three sizes, no sideways scrolling.

## 2026-11-13: Step 3, vox-agent (the SSH stand-in replaced)

- `agent/vox_agent.py`: the engine's agent, Python 3 standard library only. Signed requests (HMAC-SHA256 over time, method, path and body;
  five minutes' skew; a signature is never accepted twice), fixed operations (status, cache deletes, rescans with killing removed gateways,
  ACL reloads, seeding a domain with FusionPBX's `upgrade.php --defaults`, the synthetic calls of the post-publish check), every value checked
  against a fixed pattern, nothing through a shell; FreeSWITCH reached through its event socket on localhost. 18 tests at 100% (a fake event
  socket; PhotonVox's own client against the real agent).
- Installed on staging as a hardened systemd service (www-data). Found while installing: FusionPBX's `--defaults` writes FreeSWITCH's
  scripts, configuration and storage directories, so those are writable to the service (www-data owns them anyway); everything else is not.
- The API's side is `HttpAgent` (instances are registered with the agent's URL and secret, sealed); the SSH stand-in is gone. The staging
  proofs (66 checks) pass with everything going through vox-agent.

## 2026-11-13: Step 3, the screens, clone, voicemail to email

- **Numbers** (what each number rings, by its hours, per site), **Call flows** (ring groups, menus with keys 0–9 and the no-key outcome,
  shared mailboxes, office hours and each site's hours). Every change saves the draft whole; renaming a group, menu, mailbox or hours updates
  every reference; names are typed freely and stored in their short form. 135 web tests, coverage above the ratchet, screenshots at three sizes.
- **Clone:** another customer's call flows, hours, calling policy and features into this draft (the integrator must see both); this
  customer's sites, numbers and people stay; people matched by extension; what does not match is left for the problems list.
- **Voicemail to email:** FusionPBX's email queue sends voicemail with the recording attached; PhotonVox keeps each instance's outgoing mail
  (Platform → the instance's mail, the password sealed) and writes it to FusionPBX's `email` settings with Apply (also the upstreams), and each
  mailbox's address from the document. Proven on staging with Mailpit on LXC 800 as the SMTP sink: a SIPp caller who speaks (a looped tone,
  `call-speak.xml`) leaves a message for an unregistered user and the email arrives with the recording. Found on the way: a message of silence
  is discarded by FusionPBX (3 seconds of silence end the recording), and the greeting takes about 10 seconds before recording starts.
- For production: a Postmark server for voicemail (its token) and the sender domain's DNS (DKIM, Return-Path): Connor.
- Fixed on the way: a test fixture set its dependency override on a freshly reloaded app object instead of the one serving (another test
  reloads `app.main`).

## 2026-11-13: Step 3, the build test, a vox-agent fix, text-to-speech (decision 30 decided)

- **Sites:** a site is set up for phones from the Sites page (its 911 address, the numbers its 911 calls and other calls show, its hours):
  the gap the build test's second site found.
- **The build test** (`engine/staging/build-test.sh`): the API and worker, in the test suite's container on LXC 800, build a phone system
  through the same requests as the screens (the wizard with 30 pasted people across two sites, the second site, four numbers, a ring group per
  site; staff validate both addresses), publish it to staging through vox-agent with the post-publish check, then find a hand edit and put it
  back; SIPp then calls it (each number by its schedule, both groups, a direct line; calls out with each site's number and a user's direct
  line; 911 from each site with that site's number; international and premium refused, toll-free allowed). 31 checks, passing repeatedly.
  15 requests; the API's part 0.5 s, publishing and the check under 2 s. The "10 minutes of a tester's time" needs a person with the web app.
  Staging's database and agent are now reachable from LXC 800 only (ENGINE.md).
- **A vox-agent bug the build test caught:** two identical requests in the same second (a publish's cache deletes and its republish's) carried
  the same signature and the second was refused as a replay, failing the publish and its restore. Signatures now carry a random nonce; replay
  protection keys on it.
- **Decision 30 decided by Connor: Google Cloud Text-to-Speech, Chirp 3 HD.** Built: `app/speech` (a provider interface; Google over REST with
  an API key; four voices proposed: Kore, Charon, Aoede in US English, Kore in US Spanish), audio cached by voice and text (`speech_audio`,
  the system's own), vox-agent's `sound` operation writing the file into the domain's recordings, menus naming it, the voice chosen on Call
  flows. Proven on staging with a stand-in provider (a tone): the menu played the file (69 checks). Waiting: Connor's Google Cloud project, the
  API key and budget (ARCHITECTURE §8a lists exactly what), then the listening test (`scripts/tts-samples.py`).

## 2026-11-13: Step 3, the security review and its fixes

A review of the document, compiler, adapter, vox-agent and the routes (an adversarial read, findings checked against the code). Fixed:
- **C1, names reaching dial plans:** every key the document uses (users, groups, menus, mailboxes, hours, locations) is a constrained name and
  every site a directory UUID; the adapter also checks each generated dial plan against an allowlist of applications and variables before writing.
- **C2, numbers nobody holds:** Photon assigns numbers to organizations (`held_number`, Platform → Number stock); a draft can only use the
  organization's own numbers, and the writer refuses a number another domain holds on the engine. The wizard and Numbers pick from the list.
- **H1, who may widen calling:** `app/document/policy.py`: a technician cannot widen calling policy (international, premium, a class's reach)
  or change a site's 911 settings; those need the permission for it, checked on the draft's difference, not on the screen.
- **M1** international by an allowlist of country codes; **M2** emergency addresses cleaned before they are stored or emailed;
  **L1/L2** vox-agent: a body-size limit, stricter domain names, a negative length refused, a handler timeout; **L4** engine errors shown to
  integrators in plain words, the details kept for staff; **L6** names and emails refuse `%`, `<`, `>` and control characters (they reach
  FusionPBX's voicemail email); **L7** clone does not copy mailbox emails.
- Noted, not fixed: **L3** vox-agent's seen nonces are in memory (a replay inside the time window after a restart) and it speaks plain HTTP
  (mgmtnet carries it in production); **L5** a failed cache clear after a committed write leaves that version's rows until the next publish or
  undo; **L8** 4-digit PINs (Connor's choice, kept); **L9** no limits yet on text-to-speech spend; the Info items (the synthetic-check
  variable's carry-through, `upgrade.php --defaults` across domains, the agent secret readable by www-data).
- Tests: the API suite and critical modules at 100% (policy, emergency, the adapter), web 140, vox-agent 29; the staging proofs (69) and the
  build test (31) pass with the fixes.

## 2026-11-13: hosting on the shared Photon host (decision 18 replaced), the first deploy prepared (not run)

- **Connor's decision:** PhotonVox's cloud runs on the Vultr host beside PhotonID, the directory, PhotonConsole and PhotonBoard, its own
  compose project, database and memory ceilings, behind the shared Caddy; its own VPS with paying customers or when the host gets tight.
  ARCHITECTURE decision 18 and §16, BUILD-GUIDE GATE 1a updated.
- **Prepared:** `docker-compose.prod.yml` (no host ports, `vox-edge` with the aliases `vox-api` and `vox-web`, ceilings 704 MB in all), the
  web image (unprivileged nginx with its CSP, as the directory's), `deploy/caddy/vox.caddy` (hostnames spelled out for a graceful reload),
  `scripts/deploy.sh`, docs/DEPLOY.md (the exact first-deploy commands and what needs Connor), and `deploy/proposals-photonboard.patch` for
  PhotonBoard (the proxy overlay that keeps `vox-edge` when the proxy is recreated, the deploy and restore scripts including it, the nightly
  backup's `vox-db.dump.enc` and `vox/.env`, the watcher's containers). Read-only on the host to prepare it: its containers, networks, memory,
  the Caddy files, the backup and watcher scripts.
- **Rehearsed on LXC 800** (`scripts/rehearse-deploy.sh`, 20 checks, everything removed afterwards): the proxy stand-in joined `vox-edge` and
  reloaded without a restart while another site kept answering. Idle use about 190 MB.
- **Found on the way:** the web app linked `@photon/ui` from a sibling folder, which an image built from `web/` cannot see: the stylesheets
  and logo are now vendored (photon-ui's `sync-vendored.mjs --css --base`), as the directory does. The API now trusts `X-Forwarded-For` from
  private addresses (`--proxy-headers`), or every request behind the proxy would share one sign-in throttle.
- **GATE 1c** written as `engine/live/gate-1c.sh` and `gate-1c.sql` (check, apply, verify, undo; a column-limited read-only role, one
  `pg_hba` line beside PhotonConsole's; no iptables or mgmtnet change, since the host's overlay address is already allowed). Rehearsed on
  staging with a stand-in for photon_ro's line (13 checks; staging's `pg_hba` restored byte for byte afterwards). Not run on the live engine.

## 2026-11-13: the first production deploy (GATE 1a)

- With Connor's go-ahead, as one phase: b1 put PhotonBoard's side on the host (the proxy overlay, and the deploy, restore, backup and
  watch scripts; photonboard fea8028 and 2ee8ad3), id1 registered PhotonVox in PhotonID and connected it to the directory (its values piped
  into the host's `.env`), then PhotonVox was deployed (commit ba15639): `scripts/deploy.sh`, the proxy joined `vox-edge` with
  `docker network connect`, the site added, validated and reloaded gracefully. The proxy was not restarted and the directory answered
  throughout. Both certificates were issued first time.
- Checked: every container healthy; the worker synced with the directory and published its role catalog; the API's health, the web app
  and CORS through the proxy; PhotonID, the directory, Console and Board still answer; a manual backup holds `vox-db.dump.enc`; the watcher
  checks the four containers. About 210 MB in use; 1.7 GB still available on the host.
- The watcher mailed Connor once (22:00) because `.env` existed before the containers did, and sent the recovery at 22:15. Next time,
  create `.env` just before the stack starts (DEPLOY.md, "Learned").
- Open: nobody can sign in until an organization has `vox` switched on (Connor is choosing; Photon's own is the suggestion); the
  directory's `platform_admin` field is not mapped yet; GATE 1c is not run, and nothing touched the live engine.

## 2026-11-13: sign-in on the suite's shared module (ph-auth)

Connor found PhotonVox still showed its own sign-in page. It now follows the suite's sign-in contract through `@photon/ui/auth`
(vendored into `web/src/ph-auth` with `sync-vendored.mjs --auth`; the PhotonID directory app is the reference):
- No sign-in page: a signed-out visitor goes straight to PhotonID with the deep link kept (path, query and hash); `pages/Login.tsx` is gone and
  `/login` is an old address for home (a development build keeps a paste-a-token page there). Silent SSO; renewal by refresh token only, no iframe.
- Loop guards: a 401 just after signing in is the "We couldn't sign you in" page, never another redirect; a 401 later goes to PhotonID again.
  A 403 is always a page (No access to PhotonVox, with Sign out); "access being set up" is the shared page and checks again by itself.
- Sign-out ends the PhotonID session and comes back to `/auth/signed-out`, which goes on to PhotonID's sign-in form (`prompt=login`).
  Tokens in sessionStorage only.
- Tests: 194 web tests (the contract's unit tests in `src/auth/signin.test.tsx`, the reference token-source tests, the module's own), coverage
  above the ratchet; the API's contract test (401 JSON with `WWW-Authenticate: Bearer` and no `Location`, 403 JSON with a `code`);
  `web/scripts/signin-contract.mjs` against the dev PhotonID (id1's dev app "PhotonVox web (dev)"), 11 checks: signed out at 1440 and 390
  straight to PhotonID, the deep link back after a real sign-in, sessionStorage only, silent SSO in a new tab without a page or an iframe,
  the 401 and 403 pages without a loop, sign-out through `/auth/signed-out` with `prompt=login`, no silent sign-in afterwards, `/login`.

## 2026-11-13: Photon staff from the directory (not deployed: waiting for the go-ahead)

As PhotonConsole did (photon 16a5902): the directory's person documents now carry `platform_admin` and `partners: [{partner_id, slug, role}]`.
- Re-vendored the directory client from photonid b3e8c7f (`projection.py`'s contract text, `FakeDirectory.person(platform_admin=, partners=)`).
- `directory/projection.py` `staff_flags(doc)`: platform admin is `platform_admin is True`; **Photon staff is a platform admin or any member, in any
  role, of partner Photon** (slug `photon`). A document without the fields, or a malformed one, gives neither. Every person document sets
  `person.is_staff` and `person.is_platform_admin`; a change is audited as `directory.staff_flags` (actor "directory", no organization);
  a person removed from the directory loses both.
- The staff gate (the platform routes, and seeing across organizations) is `is_staff`, or the sub in `PLATFORM_ADMIN_SUBS`: **a fallback for
  one release**, then removed. `/me` says `is_staff` and `is_platform_admin`; the web app shows Platform to staff.
- **Photon staff with no organization of their own** (Connor today) get the shell with Platform and go there from `/`; before, they got
  "No access to PhotonVox yet".
- Migration **0006**: `person.is_staff`, and the sync cursor back to 0 so the first pull after the deploy re-reads every person document.
- Tests: the flags from eight kinds of document; a Photon member with no access, a platform admin, another partner's owner (not staff);
  leaving partner Photon (the own grant stays), becoming platform admin, removal, exactly four audit events and none for a rename; a document
  from before the fields; the fallback; the app role cannot set `is_staff`; staff see only platform-level audit rows. API 500 passed (40
  staging-only skipped), 100% coverage, critical modules 100%; web 197.

**The deploy** (when approved): `scripts/deploy.sh` (migration 0006 runs in `migrate`); the worker's next pull (within its interval) is the
full re-read. Check `/platform/directory` (cursor back up, no error) and Connor's `person` row (`is_staff`, `is_platform_admin` true, from
the directory). Rollback: the previous commit; 0006's downgrade drops the column.
- **Deployed 2026-11-13, about 22:36 UTC** (Connor approved, with 0006), after a backup (`backups-manual/pre-vox-staff-…/vox-db.dump`, read
  back). id1 then switched PhotonVox on for the organization PhotonConsole uses; the next pull brought in Connor as staff and platform
  administrator (from the directory) and owner there, with one audit event and no sync error. Signed-out deep links still go straight to
  PhotonID (desktop and phone). DEPLOY.md has the details.

## 2026-11-13: the takeover of live customers, redesigned (design only)

Connor: Hickory Church (the directory organization, PhotonVox switched on) is HUEPC on instance A, to be migrated "seamlessly". ARCHITECTURE §17
is now the plan of record: monitored, imported and compared (row level and a call matrix, with a report of what could not be expressed),
rehearsed on a staging copy (no gateways), **taken over in place** (rows keep their ids, so phones, passwords, voicemail, PINs and call history
do not notice; HTC and the numbers unchanged; one behavior-identical publish with no lost calls; a week of instant "back to hand-built"), then
the protections as a later version. §17a records the mapping. Proposed decision 32 (in place, in R1 as Step 7) and BUILD-GUIDE Step 7 and
GATE 7a for Connor; questions 19–23 in §22. Nothing changed in production.

## 2026-11-13/14: Step 7, the in-place takeover of HUEPC (decision 32), on the live engine

Connor approved it as a phase: the window runs to Saturday 2026-11-14 22:00 Eastern (Hickory Church is empty until Sunday). By then HUEPC is
either managed by PhotonVox with no behavior change and test calls passing, or fully back as it was. Each production step: exact commands in
`~/vox-takeover/stepN.sh` (outside git, mode 600, no secrets), reviewed, then "go". Never 911 or 933. Protections are not part of it.

- **Step 0, backups (22:52–22:55 UTC):** vzdump of CT 600 to `local` in snapshot mode, 31 s, 2.50 GB, zstd-checked, **protected** from the
  nightly keep-3 pruning (`vzdump-lxc-600-2026_11_13-17_52_33.tar.zst`); `pg_dump -Fc` of `fusionpbx` inside CT 600 to
  `/root/photon-changes/fusionpbx-pre-takeover-20261113.dump` (3.96 MB, 119 tables with data, sha256 234ca6fd…), copied to the NAS
  (`~/backups/ct600/` on the runner's SSDs pool, mode 600; same sha256; py's temporary copy removed).
- **Step 1, GATE 1c (about 23:10 UTC):** `gate-1c.sh` revised for Step 7 (every non-secret column of 15 tables, the dial plans included;
  20 secret columns unreadable), rehearsed on staging, then on CT 600: check clean (photon_ro's line, the iptables rule for 10.2.1.5),
  apply with all checks ok, the password moved to the runner (`~/.config/photonvox/live-ro.pass`, mode 600) and deleted on CT 600; from the
  Vultr host, port 5432 reachable over mgmtnet and a real login from PhotonVox's API container (2 domains, 10 extensions, read-only session,
  a SIP password refused). No iptables or mgmtnet change was needed. Undo: `gate-1c.sh undo` on CT 600.
- **Step 2, the export (about 23:15 UTC):** one read-only export of HUEPC through photonvox_ro from the Vultr host: 10 extensions, 10 voicemail
  boxes, 4 numbers, 1 menu (5 keys), 0 ring groups, 2 recordings, 1 FusionPBX user, 66 dial plans (domain, public, global), 1 gateway; no secret
  column. Kept on the runner (`~/vox-takeover/data`, mode 600, outside git).
- **Offline, the import and the compare-until-identical (no production access):** the importer, the builder's adoption, the compare and the
  writer that writes only differing rows (commit a6ced4b). Result on HUEPC: **the first publish is identical to the live rows** (15 objects, 47
  rows; 59 hand-built rows untouched and watched). The understanding check (each object regenerated from the document, compared by what it
  does): every number, menu key, voicemail box and extension the same, except **extension 701 (the elevator)**, whose outside and 911 calls show
  the second number; the document cannot say that yet, so it is kept exactly as it is and listed to decide. Fixed in the importer on the way:
  voicemail switched off on 3 extensions (a `voicemail` flag per user), a menu that ends the call (timeout optional), greetings that are their
  own recordings (`recording:<file>`), and 911 caller ID read as FusionPBX sends it (the emergency one, else the outbound one).
- **Staging rehearsal, before the takeover:** HUEPC copied onto CT 610 (`engine/staging/load_copy.py`: same domain and row ids, random secrets,
  the gateway a SIPp stand-in with the live gateway's id, never a carrier); the call matrix (`engine/staging/takeover-calls.sh`) passes 22 of 22:
  internal calls, the menu, a key, each of the 4 numbers, a call out.
- **Found: HUEPC's phones have no 911 route on the engine.** None of the 52 enabled dial plans a call from its extensions passes through (the
  domain's and the global ones) matches 911, 933, 9911 or 1911; the outbound routes all need 10 or 11 digits. A 911 call through FusionPBX
  would end with no route. Whether the phones reach 911 another way (a second account, the HT801's line) is for Connor. Read from the export,
  never dialed. Not changed by the takeover (its first publish is a no-op); raised with the operator at once.
- **Staging rehearsal, through PhotonVox (offline, about 23:20–23:55 UTC):** the copy adopted and published through the API and the worker
  exactly as on the live engine (no vox-agent; the instance's own gateway): 15 objects, 47 rows, **every row of the domain identical after the
  publish, to the last date**; the drift check ready. **The 22 calls after the takeover: identical to the run before.** The rollback
  (`engine/live/restore_domain.sh`: the domain's rows in the nine writable tables back from the pre-takeover dump, in one transaction, through a
  scratch database) rehearsed: a renamed extension, a deleted number, a stray dial plan and an edited hand-built detail all put back exactly
  (fingerprints identical) in 2.5 s; the calls identical again; nothing left behind. Fixed on the way: the scratch folder (postgres cannot
  enter /root) and reading the root-only dump.
- **The write role (`engine/live/gate-rw.sh`/`.sql`) rehearsed on staging:** a member of photonvox_ro, insert/update/delete on the nine
  tables PhotonVox writes and nothing else, no secrets readable; the takeover run as that role, including a hand edit put back through
  staging's vox-agent (a real write). Found on the way: the writer's upsert read `xmax` (RETURNING), which needs table-wide SELECT; it now
  writes an existing row with an UPDATE and a new one with an INSERT (it already knew which exist), so the role stays column-limited.
  Staging's roles undone and its pg_hba restored byte for byte afterwards; a clean copy reloaded.
- **Operator commands** (`python -m app.manage`: add-instance, adopt, publish, drift, show) so the production steps run from reviewed files,
  each audited with the operator's name.
- **Step 3 (about 23:47–23:55 UTC):** 3A: PhotonVox's database backed up (`backups-manual/pre-vox-takeover-code-…`, read back), the takeover
  code deployed (6524735, migration 0007), every container healthy, every Photon site 200. 3B: the write role on CT 600 (`gate-rw.sh`):
  check clean, apply with its 8 checks ok, the password moved to the runner (`~/.config/photonvox/live-rw.pass`) and deleted on CT 600, a
  real login from the Vultr host (reads, may update extensions, may not update domains, refused a SIP password). No vox-agent: not needed
  for a no-op publish. Undo: `gate-rw.sh undo` on CT 600. (Writing step 3, one read-only command ran on the Vultr host before its go: a
  look for a deploy marker; it changed nothing. Said so to the operator.)
- **Steps 4 and 5 written for review** (`~/vox-takeover/step4.sh`, `step5.sh`): 4 = the export again (the operator added an "Emergency-911"
  route by hand, Connor's approval; the takeover leaves it as a hand-built extra) and the compare again, then the live engine registered in
  PhotonVox (its own HTC gateway, no vox-agent, the write role) and HUEPC adopted through `app.manage` (reads only, proves the no-op). 5 = a
  fresh dump (also to the NAS), the domain's fingerprints, the first publish, the fingerprints compared and the drift check, the test calls
  placed by FreeSWITCH (`engine/live/test_calls.sh`: extension to extension, the menu, one carrier loop to the main number; never 911, 933 or
  9911, refused by the script), the 911 route read; the rollback (R0 PhotonVox only, R1 the domain's rows from the dump, R2 the vzdump with
  Connor) written in the file before anything runs.
- **Step 4 (about 00:05 UTC 2026-11-14):** 4.0 the export again (the operator's Emergency-911 route in it: order 5, enabled, 12 details) and the
  offline compare again: IDENTICAL, 15 objects, 47 rows, 72 hand-built rows (59 + the 911 route and its details), only extension 701 differs
  if regenerated. 4.1 Hickory Church (organization 1fe5a7d9…) has one site, "Hickory Church" (dca2b67a…): id1 not needed. 4.2 the live engine
  registered in PhotonVox as `live-a` (its own HTC gateway by id, no vox-agent, the write role's login sealed). 4.3 HUEPC adopted for Hickory
  Church through `app.manage adopt`, which read the engine as photonvox_rw and proved the no-op: objects 15, rows 47, extras 72, one item to
  decide (extension 701). PhotonVox shows it as new, adopted, no version yet. Nothing was written to the engine.
- **Step 5, the first publish (2026-11-14, 23:59–00:02 UTC; Hickory Church empty until Sunday):** 5.0 the test-call and restore scripts on
  CT 600 (checksums equal); a fresh dump (`/root/photon-changes/fusionpbx-pre-publish.dump`, 4.2 MB, also on the NAS, sha256 equal); the
  domain's fingerprints (9 tables); 7 registrations, no channels, PhotonConsole's shim active. 5.1 **version 1 published: ready, no check
  gates (adopted), nothing written.** 5.2 **the fingerprints after: IDENTICAL (empty diff); drift: 0 changed, 0 missing, 0 extra, 0
  hand-built changed.** 5.3 test calls placed by FreeSWITCH: 101 → 100 bridged to the registered phone (rang, hung up after 4 s); the menu
  answered; **the carrier loop**: 101 → the main number out through the HTC gateway on HTC's profile, back in from HTC to the main number and
  into the menu; every leg hung up, the four call records NORMAL_CLEARING. Never 911, 933 or 9911. 5.4 the Emergency-911 route read, never
  called: order 5, enabled, md5 7d2d09fa…d2d1 before and after; 7 registrations again, no channel left, the shim active; PhotonVox shows HUEPC
  ready, version 1, adopted; the rows still identical after the calls.
- **HUEPC is managed by PhotonVox**, behavior unchanged. Rollback stays ready for the week (step5.sh R0/R1/R2; the dumps kept on CT 600 and the
  NAS). Hand edits are found by the drift check (on PhotonVox's rows and the 72 hand-built ones) and nothing locks Hickory Church out of
  FusionPBX's screens; putting a hand edit back needs vox-agent on CT 600 (a later step: until then such a publish is refused before it commits).
  Next, with Connor: extension 701's caller ID, the protections version, vox-agent on CT 600 (port 8781).

## 2026-11-14: after the takeover

- **Connor:** the GitHub repository ConnorEhrgood/photonvox exists (origin). Before the first push the history was checked: no `.env`, dump,
  export, inventory report or `~/vox-takeover` data was ever tracked; no private key; none of the real passwords or secrets appears in any
  commit; no HUEPC phone number. The HUEPC domain name appears only in ARCHITECTURE (a design fact since the first revision; also in
  PhotonConsole's docs). The push itself is the operator's (this session's permissions do not allow it).
- **Connor:** HUEPC's 911 addresses for …4424 and …2300 are confirmed on file with HTC; extension 701 (the elevator) is as intended ("dials the
  number it needs"): the importer's one "decide" item is closed. Both in §17a.
- **The protections version, rehearsed on staging's copy of HUEPC (export 2) and prepared for Connor (`~/vox-takeover/protections.sh`, not
  run).** The first rehearsal failed one check (the premium route: nothing found): the hand-built `Block-premium-and-Caribbean` still ran
  ahead of PhotonVox's block, because the retire list never arrived. `scripts/remote-test.sh` wrote the staging settings unquoted and the
  test container sourced them, so `a|b|c` became a shell pipe (a password with `$` or a space would have broken the same way); each value is
  now shell-quoted. Then: **published with 7 of 7 checks** (four inbound numbers, the premium block, 911 and 933 read, never called), drift
  empty, the five retired routes switched off and kept. **46 calls** (`engine/staging/protect-calls.sh`): the takeover's 22 again, then
  national numbers dialed as +1, 1 or ten digits reached the carrier as ten digits, toll-free, 988 and 711 went out, 1900/900 premium and
  1876/809 Caribbean refused with nothing sent to the carrier. (The takeover script leaves LXC 800 in FreeSWITCH's loaded providers ACL; the
  new script resets it first, or the phones' calls land in the public context.) **The undo** (`app.manage republish <org> 1`, new): all 559
  rows of the domain equal the takeover's (FusionPBX's bookkeeping columns aside), and the takeover's 22 calls pass.
- For the live engine: vox-agent gains `VOX_AGENT_OPERATIONS` (CT 600: status, cache/delete and check only; seeding a domain, rescans, ACL
  reloads and greetings answer "no such operation") and a systemd drop-in that lets it write only FusionPBX's cache; `app.manage set-agent`
  keeps an agent's secret only after a signed status call succeeds (`set-agent … off` removes it). `test_calls.sh` never dials 988 or an N11
  code, its carrier loop carries the calling extension's toll_allow (PhotonVox's routes check it; tried on the protected copy), and it reads
  each extension's classes and 911 number. Retiring the two specific HTC routes changes no call (same carrier, same ten digits; one only
  matches caller 400, which no extension has). The emergency caller ID stays what Emergency-911 sends today (…4424; 701 …2300).
- `protections.sh` (for Connor's go, part by part): P deploy main (home briefs, migration 0008; backup first; two `.env` values), A vox-agent
  on CT 600 port 8781 (the mgmtnet grant gains tcp/8781: the mgmtnet repo's change, for Connor), B ten-digit format and readopt, C the 911
  address (Connor), D the dry run (read), E dump and fingerprints, F protect-apply and publish, G drift, fingerprints, test calls. Rollback
  written first: U0 `republish 1` (rehearsed), R1 the domain's rows from E's dump, R2 the vzdump with Connor; the agent's removal.

## 2026-11-14: PhotonEntry's door stations (a1's contract, approved by the operator within Connor's plan; built, not deployed)

- **Review sent to a1 first;** a1 agreed all seven points and updated photonaccess (7f9c397, 32839f9): server = the phone system's SIP domain,
  username = the extension, station ids = door keys, the call UUID as the call's id, ended_at may lag, published doors only, 400s; and a1's
  question led to `sip.outbound_proxy` (optional, null unless an engine's `sip_access` sets it; customer SIP domains resolve publicly through
  a wildcard, checked for the live engine). No "dial" field: PhotonEntry sets the call button to "0" (anything a door dials rings its flow).
- **Built:** `doors` in the document (validation, site-scoped policy, compiler, adapter), migration 0009 (integration tokens, hashed;
  `pbx_instance.sip_access`), capability `vox.entry.manage` (admin, owner; sensitive), the two read-only endpoints, vox-agent's read-only
  `door-calls`, `check_xml` allowing exactly one engine-run command (the door's answer log line), the web app's Doors section and Settings →
  PhotonEntry connection. API 564 passed, critical modules 100%; agent 31; web 226; answers validated against PhotonEntry's own schemas.
- **Proved on staging's engine (engine/staging/build-test.sh, 42 of 42):** a door calling rings a desk phone and a ring group; the
  answerer's "#" (RFC 2833 from the SIPp phone) is received by FreeSWITCH and sent on to the door as RFC 2833; a door dialing an outside
  number rings its flow and nothing reaches the carrier stand-in; the door's log lines name who answered (100; 120 through the group).
  Findings on the way: FreeSWITCH refuses an exported `${…}` value on the answering leg, and FusionPBX replaces a hangup hook set before the
  transfer, so the door's own leg logs at answer (`callee_id_number`, escaped twice); FusionPBX's call record puts the answering extension,
  not the door, in `extension_uuid`, so ended calls are found by the logged call id or the caller's number. vox-agent on staging was
  updated (bind 10.10.0.60:8780 as documented).
- **Not expressible yet:** an outside number (a mobile) as a door's outcome; when it comes, the trunk leg needs the same "#" proof.
  **For the live engine, later:** its vox-agent allows status, cache/delete and check only (protections.sh); doors there need `door-calls`
  added to `VOX_AGENT_OPERATIONS`, and the read role must read `v_xml_cdr.caller_id_number` (call history columns; to verify then).

## 2026-11-14: a dev PhotonVox for PhotonEntry's integration tests (Connor's go; not production)

- LXC 800, `/root/vox-dev`, compose project `photonvox-dev` (`docker-compose.dev-lxc.yml`, `scripts/dev-stack.sh up|seed|status|down`):
  database, migration and API only, containers labeled `com.photonvox.owner=photonvox-dev`, API on 10.10.0.80:8113. Dev PhotonID (the dev
  Zitadel) as issuer; no directory sync, no worker, no web app; `.env` made there (secrets never printed). Nothing global pruned.
- Seeded (`api/scripts/dev_entry_seed.py`): organization e0e0e0e0-…-a1 "PhotonEntry test (dev)", two doors (150 → Front desk, 151 → a
  group) on the staging engine (CT 610) in domain `entry.vox.test`, published with 4 of 4 checks; the instance's `sip_access` names the
  outbound proxy 10.10.0.60:5060 (the test domain does not resolve). A token went to a1 directly; the seed output is in
  `~/keys/photonvox-dev-entry-seed.json` (mode 600).
- Found: staging's adapter could not read `v_xml_cdr`; it now reads six columns of it (ENGINE.md), and door-calls logs why when the engine
  does not answer. Checked: door-stations and a real door call's door-calls (answered by 100, "#" pressed), both valid against PhotonEntry's
  schemas; 401 without a token.

## 2026-11-14: the HUEPC protections, parts P and A (Connor approved the file; the operator's go per part)

- **P** (about 04:35 UTC): 6ff13a7 deployed, migrations 0008 and 0009 (docs/DEPLOY.md). Decision 33 is in it (988, 711, 311 routed for
  every system; 211, 411, 511, 611, 811 not).
- **A** (about 04:41 UTC): mgmtnet grant console → gateway:fusionpbx tcp/8781 (mgmtnet f577100; `mgmtnet diff` also reported the live
  table "differs (hand edit?)": its drop rules carry counters, which change the hash it compares; the rules read without counters equal
  what was last loaded, and the only rendered change was the 8781 accept). On CT 600: vox-agent 0.1.0 as www-data, writing only FusionPBX's
  cache, on 10.10.0.21:8781, operations status, cache/delete and check; the firewall rule in the same form as 8780's
  (`-i wg-mgmt -s 10.2.1.5/32`), persisted as one line inserted into rules.v4 (backup rules.v4.bak-vox-8781; `iptables-restore --test`
  passes; never iptables-save: fail2ban's chains, the operator's rule). Unsigned 401 on CT 600 and from the Vultr host; registered on
  live-a after a signed status (FreeSWITCH 1.11.1, 7 registrations); signed seed-domain, reloadacl and door-calls answer 404.
- **B** (about 04:44–04:47 UTC): drift 0; HTC set to ten digits; readopt proved the no-op (15 objects, 47 rows, 72 hand-built rows). Drift
  then showed extension 701 (outbound and 911 caller ID): the published version 1's document came from step 4's importer (701 without a
  caller ID of its own), the readopted adoption from the deployed one (701 showing …2300). The engine had not changed; but version 1 had
  stopped being a safe undo (republishing it, or the put-back after a failed check, would have changed 701). **B.5** (the operator's go):
  the readopted draft published as version 2, writing nothing (the domain's fingerprints identical before and after); drift 0; version 1
  superseded. The protections' undo is now "republish 2". (Staging could not show this: its adoption was made with the current importer.)
- **C**: HUEPC's site 911 address 210 Main St, Hickory, PA 15340 (on file with HTC; Connor), validated with `set-911`; drift 0.
- **D** (about 04:49 UTC): the dry run, nothing written: blocking nothing; 75 new rows, 15 changed (dial plans switched off; extensions'
  toll_allow and 911 caller ID); calls as rehearsed; table in `~/vox-takeover/data/dryrun-table.txt` for the operator before E and F.
- **E** (about 04:54 UTC): scripts on CT 600 (checksums equal); a fresh dump `/root/photon-changes/fusionpbx-pre-protections.dump`
  (4.2 MB, sha256 7236…13e8, the NAS copy equal); fingerprints unchanged since version 2; 7 registrations; Emergency-911 order 5, md5
  7d2d…d2d1 (as at step 5).
- **F** (about 04:55 UTC): protect-apply (protections on, five routes to retire), then **version 3 published: ready, 7 of 7 checks**
  (the four numbers reached their menu or extension, the premium probe blocked, 911 and 933 read from the plan).
- **G**: drift 0; only v_extensions, v_dialplans (12 → 20) and v_dialplan_details (77 → 144) differ; every extension
  national:service:toll_free with its 911 caller ID written (…4424; 701 …2300); Emergency-911 unchanged (same md5), photonvox.emergency
  (933) after it. Test calls: 101 → 100 rang the registered phone; the menu answered; the carrier loop left through HTC as ten digits and
  came back into the menu; every leg hung up; 7 registrations; FreeSWITCH, vox-agent, the shim and fail2ban active. PhotonVox: ready,
  version 3. Never 911, 9911, 933, 988 or an N11 code. **The HUEPC protections are live.** Undo for the week: `republish 2` (U0), E's
  dump (R1), the vzdump with Connor (R2).

## 2026-11-14 — photon-ui's sign-in re-vendored and deployed (643f983; id1's request)

- `sync-vendored.mjs web/src --css --base --auth`: only `ph-auth/signin.ts` and its test changed (photon-ui 2bceada): a session whose
  stored scope lacks a scope the app asks for now (the directory's audience, for the switcher) is dropped once per scope. tsc clean,
  229 tests, build OK.
- Deployed about 14:41 UTC on the operator's go (see DEPLOY.md): 0009, healthy, HUEPC ready 3, signed-out deep links straight to PhotonID.
- QA account: an old-style session (token and stored scope without the directory's audience) was dropped once; the new token reads the
  switcher's list (200); no loop. A first attempt that only stripped the audience from the request was not dropped: the app stores the
  scope it asked for, so only a session from the older app (which never asked) is old-style. That is the real case.


## Shell re-vendored (photon-ui 7c74bc7)
- `sync-vendored.mjs web/src --css --base --auth`: only `ph-components.css` changed. The sidebar's full-height column (ccc0a84's rule, now
  shared) and the sidebar above positioned page content (z-index 50, below dialogs and the app switcher). Vox's own copy of the rule is gone
  from app.css. 238 web tests pass; the demo screenshots show the column the page's full height.


## 2026-11-27 — The demo runs: `demo seed`, the simulator, and four things it found (not deployed)

Asked to carry PhotonVox on. Everything open in production waits for Connor (below), so the next unblocked piece was the demo (DEMO.md §4):
its phone system by command and its live simulator, against staging and the dev PhotonVox on LXC 800. Nothing in production was read or changed.

- **The demo by command** (e4462d7): `manage add-instance … simulated`, `demo seed <instance>`, `demo remove`; tests in
  `api/tests/api/test_demo_seed.py`. Staging got the dashboard's read grants and the repository's vox-agent (d629b46), reinstalled once
  more for check calls without a record.
- **The simulator** (`sim/`, `scripts/demo-sim.sh`, `engine/staging/demo/`; DEMO.md §2 has the design as built): a traffic model held to the
  demo's document by a test, a scheduler in two containers on LXC 800 (the carrier's side on the host's address; the phones' own calls from
  a routed network `172.31.61.0/29`, with a route on CT 610), one SIPp answering for all 22 phones, callers that say who answers
  (`X-Sim-Answer`, `X-Sim-Ring`), a voicemail tidy timer on CT 610, a 35-day back-fill written as FusionPBX writes records. Running since
  about 22:01 UTC: 22 of 23 phones registered (the conference room is left offline on purpose), about 21 MB of memory in all, calls placed
  as modeled (first: 108 to 100, answered, 19 s). Rollback: `scripts/demo-sim.sh remove`.
- **Found by running it, fixed, on `main`, not deployed:**
  1. A ring group that rings **one after another** only ever rang its first member (ENGINE.md). No customer has one yet.
  2. **Every publish left one or two "missed calls"** on the dashboard (the check calls' records). The agent no longer writes them; the
     dashboard leaves the old ones out. Hickory's dashboard has these today.
  3. A **page** counted as an outside call plus one inside call for each phone paged; it is one inside call.
  4. **"% answered" counted voicemail and hang-ups after a menu as answered.**
  Also: a caller in a menu or leaving a message showed as "Ringing in" on the live list (now "A caller").
- **Proven on staging:** every kind of call the model has (in: answered, missed, voicemail, by a menu key, closed hours with and without a
  message; phone to phone; out; a page), the leasing group in turn (second member after 15 s, third after 30 s), a publish with checks that
  leaves no record, the dashboard computed by the dev PhotonVox with the agent's `live` (screenshots: `scripts/demo-dashboard.sh`, then
  `web/scripts/dashboard-shots.mjs`).
- **A slip:** while testing by hand, a SIPp message trace printed one demo phone's SIP password (extension 100, staging only) into this
  session's output. The demo was removed and seeded again (every password new), and nothing in the simulator traces or prints one.
- Suites: API 646 passed (critical modules 100%), web 264 (98.0 / 90.6 / 97.4 / 99.1), agent 64, simulator 11.
- **A doubt about the deploy log:** today's deploy (51b9510) is logged "no migration", but it contains migration 0010 and the dashboard as
  home, and the `migrate` service runs before the API. Production was not read to check (DEPLOY.md).
- **Waiting for Connor:** a deploy of the fixes above; vox-agent on CT 600 brought to the repository's (`live`, `VOX_AGENT_DOMAINS`, no
  check records); VOX-B-1 (`engine/live/gate-rw-scope.sql`); VOX-B-13 (the plaintext live credentials on the runner); the demo in production
  (DEMO.md P2–P5); the GDMS API key and two Grandstream phones (Step 4); the Google text-to-speech key, Postmark's voicemail token, HTC's 911
  contact (Step 2).
- **Next, without anyone:** nothing large. With the GDMS key: Step 4.

## 2026-12-11 — Phase A started (Connor): the app stays its own app; the first A0 spike on staging

- **Connor's decisions today:** the PhotonVox app (§18a) starts now, beside R1's open Steps 2 and 4–6 (A1 no longer waits for GATE 6), and it
  is **its own app**, not a module of the suite's Photon app (photon-suite ARCHITECTURE §6; `~/projects/photonapp` marked superseded). The
  Photon app (`photon-app`) is Capacitor, which cannot own CallKit audio or wake for calls, so calling would not fit it anyway.
- **Spike 2a done (SPIKES.md §2a):** staging's FreeSWITCH terminates WebRTC from a browser over WSS, both directions, Opus with DTLS-SRTP;
  Opus ↔ G.711 costs about 2.5% of a core per call (8 concurrent calls measured). Found: FreeSWITCH needs a STUN/TURN candidate (its
  candidate ACL and no mDNS), Chrome's Local Network Access blocks public pages from private addresses, and a profile restart hung.
- **Staging changed** (staging only, listed in SPIKES.md §2a with backups): Opus loaded and last in the codec list, WSS on 7443, private ICE
  candidates accepted, extensions 9001–9010 in `spike.vox.test`. **The demo was down about 3 minutes** (19:13–19:16 UTC) when the profile
  restart hung; FreeSWITCH was restarted and all 22 demo phones came back on their own. On LXC 800: the SIPp echo `vox-spike-a0-echo`.
- **Tooling:** Go 1.27.5 in `~/opt/go` (for vox-gateway). Playwright: `spikes/a0-webrtc` pins `playwright-core` to web/'s version and
  launches the cached Chromium 1248 (`SPIKE_CHROME`).
- **Spike 2b done (SPIKES.md §2b):** a Go gateway prototype (sipgo) registers the device to the extension over WSS and passes SDP to a
  browser that has no SIP at all; calls both ways (200 OK 130 ms after the INVITE; outgoing answered in 53 ms), hang-ups both ways, and the
  desk phone and the app ringing together with whichever answers first winning (both orders tested). Found: in-dialog requests must be
  pinned to the gateway's connection; FreeSWITCH's offer to the app put G.722 first (proposal: a separate `apps` sofia profile, Opus first,
  so the desk phones' profile never changes on the live engine).
- **Spike 2c done (SPIKES.md §2c):** relay-only calls through coturn over TCP and TLS with per-call REST credentials. Open: TURN on 443 beside
  FusionPBX's web pages (GATE A1a).
- **A slip:** clearing a stuck spike call, `hupall` was run on staging; it ends every call there, so at most one demo call in progress was
  cut. `uuid_kill <uuid>` is the right tool.
- **Left on staging and LXC 800 for A1** (removal in SPIKES.md §2): the WSS binding, Opus, the candidate ACL, extensions 9001–9010, the SIPp
  echo and coturn containers.
- **Next:** A0's device spikes wait for GATE A0a (an iPhone, an Android phone, a Mac or Xcode Cloud). A1 (the real gateway, the
  `@photonvox/calling` engine, the browser softphone, device enrollment) can start now on staging; it needs GATE A1a only to reach the
  live engine.

## 2026-12-11 (evening) — A1 under way; Step 5 planned

Connor: "keep progress rolling while you wait for me." Everything below is on the runner, LXC 800 test projects and read-only on CT 610;
nothing in production was read or changed.

- **Plans:** `docs/A1-PLAN.md` (phase A1: 14 packages P0–P13 plus the lead's L0–L3, decisions D1–D21) and `docs/STEP5-PLAN.md` (R1 Step 5 on
  PhotonVox's side, WP0–WP11), each merged from independent drafts and checked against the repo. A1's defaults that need Connor's yes are
  listed in A1-PLAN §17 (D1 WS to an `apps` profile, D7 explicit person links with no partner links, D10 desk-only/app-only, D15 a 911 call
  survives revocation, D16 apps never take pages); Step 5's questions are in STEP5-PLAN §9.
- **L0 done** (SPIKES §2e): dial strings are all `NULL` and fall back to the domain default (`sofia_contact(*/…)`), so app-only is
  `sofia_contact(apps/…)`; park is `*5900` (auto) and `*5901–*5999` on lot `park@<domain>`; the candidate ports are free. **Found:** FusionPBX's
  event guard would block 127.0.0.1 after one failed registration (no allow node covers it, and its chains run before the loopback accept);
  P9 adds an allow node in an access control no profile applies.
- **P0 merged** (dfb65c1): `gateway/` and `packages/calling/` skeletons with their make targets and coverage gates, the web alias to the
  package, the web image built from the repo root (an allowlist `.dockerignore`), and **parallel-safe LXC 800 test runs**
  (`VOX_TEST_PROJECT`, stricter `VOX_TEST_DIR`, a guard test). Reviewed by two independent reviewers; 7 findings fixed with tests. Full suite
  646 passed, smoke green. Known: one API unit test needs `SECRETS_KEY` in the environment (fixed in P4).
- **In progress:** A1 P1 (contracts), P4 (where calls ring), P8 (vox-agent); Step 5 WP1 (pure rules) and WP2 (Console feed contract).
- Worktrees live in `~/projects/photonvox-wt/` (sibling repos are symlinked there so `../photon-ui` resolves); branches `a1/*` and `s5/*` are
  merged by the lead and removed.

## 2026-12-12 — A1 and Step 5: wave 3 merged so far

Each package below was built in its own worktree, reviewed by two independent reviewers (spec conformance; adversarial), fixed with a
test per finding, and merged by the lead after the suites ran again on `main`. Nothing on staging or production changed.

- **Merged:** A1 **P1** (contracts in three languages), **P4** (where calls ring; full API suite 1351 passed), **P8** (vox-agent gateway
  secret, `parked` in `live`), **P7** (`@photonvox/calling`: 1008 tests), **P5** (vox-gateway core), **P9a** (engine scripts); Step 5
  **WP1** (with a second review round: 25 more findings fixed, one blocker: alternating broken and unanswered status reads never became an
  outage), **WP2** (Console feed contract), **WP3** (vox-agent 0.3.0 with bounded reads, the monitoring client, the simulator answering OPTIONS).
- **Go raised to 1.27.5 for PhotonVox** (A1-PLAN D18, lead's call): govulncheck found GO-2026-7052 (net/http http2) and GO-2026-7038
  (encoding/json) reachable in 1.27.4; both fixed in 1.27.5, installed checksum-verified at `~/.local/go1.27.5`. The shared `~/.local/go`
  (PhotonGuard, PhotonEdge, still 1.27.4 with the same advisories) is untouched: **Connor's call**.
- **Extension 112** (P7): the app does not treat 112 as an emergency number by default, because PhotonVox lets an organization use 112 as
  an extension (staging's `build.vox.test` has one); 911 always is. Reserving 112/8112/9112 as extensions is **Connor's call**.
- **Found by P9a's review:** coturn checks a peer's address but not its port, so its relay could reach any UDP port on the engine over `lo`.
  A drop line keeps relayed packets to FreeSWITCH's RTP range, and coturn will not install without it. **snmpd** on CT 610 answers community
  `public` on 0.0.0.0:161 (read on staging today: only `lo` reaches it, INPUT is DROP with no 161 rule); CT 600 likely the same; a GATE A1a item.
- **Connor (2026-12-11 late):** FreeSWITCH restarts on CT 610 are fine for the next few days (no meaningful demos).
- **Running:** A1 P2→P3 (vox-api devices, pairing, registry push), P6 (gateway SIP and calls, the testbed), P10 (browser softphone).
  Step 5 WP4 waits for P2's migration 0011.

## 2026-12-12 — Adding a client's domain, made routine (branch `engine/domain-add`; not merged, nothing run on live-a)

Connor asked for it the same day: onboarding is frequent and "needs to be solid and reliable". He approved the five items below, not any
production change. Everything ran on disposable engines on LXC 800 (and reads of staging's FreeSWITCH binaries); CT 600 and CT 610's demo
were not touched or read.

- **Scratch engines** (`engine/scratch/`, docs/ENGINE.md): FusionPBX 5.5.12 at staging's pins with production's FreeSWITCH build copied
  from staging, in throwaway containers. Found building them: FusionPBX's `switch` settings (storage, voicemail, scripts folders) come from
  FreeSWITCH's event socket during `--defaults`; the first image ran without FreeSWITCH and had none. Fixed, and everything redone.
- **1, domain-scoped creation.** `upgrade.php --defaults` writes 32 dial plans and 335 details (and two recordings folders) for a new
  domain, the same for every domain but the domain, the ids and six random PINs. Pinned as a contract (`api/app/engine/defaults/
  fusionpbx-5.5.12.json`, sha256 in `defaults.py`); PhotonVox writes those rows itself, through the adapter, in that domain only. A
  FusionPBX version without a reviewed contract refuses. Proved: 23 of 23 call checks the same in a domain added this way and one seeded by
  `--defaults` (`engine/scratch/ab_calls.py`).
- **2, what `--defaults` does to existing domains** (a copy of HUEPC, export of 2026-11-13): the first run adds 31 standard dial plans
  to HUEPC (eavesdrop and intercept enabled among them), changes 28 details of three hand-built routes (911 among them: the rows, not the
  XML FreeSWITCH runs) and two columns of its 10 voicemail boxes, and makes folders; the second run changes only `update_date` of each
  domain's `domain-variables`. A normalization run on live-a is not safe as it is (docs/ENGINE.md).
- **3, one guarded command** (`manage add-domain`, `app/engine/domains.py`, critical module at 100%): the agent's switch and the contract,
  a backup through vox-agent, one transaction that proves no other domain's rows changed and reads the new rows back, then the agent told,
  checked again, undone on any failure; idempotent. A first publish runs the same. `manage remove-domain` is its undo. vox-agent 0.4.0:
  `seed-domain` removed; `backup`, `domain/add`, `domain/remove` opt-in (never in the default list); `status` reports FusionPBX's version;
  100% coverage. Proved on a scratch engine with the live roles and the scoped grant, as `photonvox_rw` (16 of 16).
- **4, HUEPC under PhotonVox:** from the takeover's export, PhotonVox manages 47 rows and watches 72; it does not see the 2 greetings'
  rows and a FusionPBX user and its link; HUEPC lacks 31 of the 32 standard dial plans. The drift check now lists dial plans, menu options,
  group members and boxes added by hand, reports the domain row switched off or renamed, and (after `manage watch-outside`) global dial
  plans and recordings changed. HUEPC's drift stays 0 by construction (its known rows are excluded); to confirm after the deploy (P1).
- **5, Step 2 groundwork:** `engine/live/backup_engine.sh` and `restore_engine.sh`, and the drill between scratch engines (31.5 s; every
  row and file back, gateways off, on an internal network). `gate-rw-scope.sql` revised for adding domains (insert and delete of the
  domains PhotonVox created only, never an update of a domain row, a claim list Postgres checks) and proved on a scratch engine: 20 checks,
  undo exact. The production steps R1-R2 and P1-P9 are in docs/DEPLOY.md, each for Connor's go.
- **Tests:** API suite on LXC 800 green with coverage, critical modules at 100% (`defaults.py`, `domains.py` added); the 25 lines not
  covered are main's own (dashboard, monitor timing, importer); vox-agent 127 at 100%; API unit tests; engine scripts; the LXC 800 guards.
- **For the merge:** `api/app/manage.py` and `docs/DEPLOY.md` also change on `s4/enroll`: keep both (DEPLOY.md "Adding a domain to an
  engine" says how s4's steps 9 and 10 become `manage add-domain`). vox-agent's version is 0.4.0 here; if another branch reaches main
  first with that number, this one takes the next. A1-PLAN's check that `seed-domain` leaves the `apps` rows alone is moot (no seeding).
  A publish of a **new** domain on staging (CT 610, agent 0.1.x) is refused until its agent is updated with the three operations: the
  demo's existing domain is not affected.

## 2026-12-12 — Step 4's demo slice: GDMS, barcode enrollment, adopting HUEPC's phones (branch `s4/enroll`, not merged, not deployed)

Connor asked for a demo next week: on vox.photonind.com, scan a boxed GRP2602G, pick a user, Add, and the phone provisions from GDMS, registers
and calls, on a real Photon organization on the live engine. Built in the worktree `photonvox-wt/s4-enroll`; nothing in production was read
or changed (no ssh to prod, CT 600 or CT 610).

- **GDMS** (`api/app/gdms/`, docs/GDMS.md, contract/gdms/): the reference's apiDoc data parsed as JSON (64 entries); a client with the password
  grant, signing, retries, and the calls enrollment needs; credentials sealed (the password never kept, only sha256(md5)); a fake GDMS that checks
  the same signature and refuses as GDMS does. **Verified read only on the real API** with PhotonVox's own client: token (about 24 hours),
  organizations, sites, devices, SIP servers, and line 1 of HUEPC's moved phones. Found: the API user has no default organization, so `orgId` goes
  in the JSON body of every call, GET included (14007 otherwise); the account now sees "PhotonVox" (196883), "PhotonVox staging" (196886) and
  HUEPC's former organization; GDMS names the GRP2602G `GRP2602`. **No organization can be created by the API** (decision 11 confirmed).
- **Enrollment** (`api/app/phones/`, `routes/phones.py`, migration 0017, provisional): the 911 rule first (no phone at a site without a validated
  address, said on the scan screen before any scan); a phone for a user, a new user (published first, then the phone) or nobody; each GDMS step
  recorded and retried; GDMS's refusals in a sentence (30010, 30011, 30012); removal (deletes the device in GDMS). The push receiver takes a
  notice only (a secret token in its address) and the status is read from `device/list`; "registered" is the engine's, through vox-agent's `live`.
  Operator commands: `gdms set/check/push/adopt/off`, `set-sip-access`, `unpublish` (the rollback of a first publish).
- **Adopting HUEPC's phones** (Connor, the same day): the operator moved them by hand into "PhotonVox"; `gdms adopt` records them read only
  toward GDMS, matching line 1's SIP user to the extension; nothing is ever pushed to an adopted phone, and removing one is refused.
- **Web**: Phones (the list) and Add phones (site, the 911 rule, Scan or Type/paste, who it is for, the live card). The scanner uses the
  browser's BarcodeDetector where it exists and ZXing (`@zxing/library` 0.21.3, plain JavaScript, a lazy chunk; 0.22+ needs Node 24) elsewhere;
  nginx now allows the camera for the app's own origin (`camera=(self)`; it was `camera=()`, which would have blocked the scanner).
  `web/scripts/scanner-camera.mjs`: three synthetic labels (Code 128 bare, Code 128 with prefixes, a QR with several fields) as a fake camera in
  headless Chromium (no BarcodeDetector there, so ZXing: the iOS path) read in 0.8–1.6 s each at all three sizes, then Add and the card to
  Registered against fixtures. Screenshots looked at.
- **Deferred:** the password rotation on removal (decision 13: the writer only generates passwords for new rows), moving a phone to another
  user, templates and XML, tasks, the model table, the full periodic list.
- **Tests:** API full suite on LXC 800 passed, critical modules at 100% (now also GDMS signing, GDMS credentials, the enrollment rules and the
  phones routes); web 307 passed (98.2 / 91.6 / 97.5 / 99.0).
- **Production steps for the demo** (organization, 911, HTC number, GDMS, deploy, seeding the new domain on live-a with HUEPC's fingerprints,
  vox-agent's domains, publish, the enrollment test, each with its rollback): docs/DEPLOY.md, "Step 4's demo on the live engine".
- **At merge:** 0017's `down_revision` becomes main's head (A1's 0011 is on main since c80499f; Step 5 brings 0015 and 0016); `manage.py` and
  `models.py` will conflict with A1's and Step 5's additions.

## 2026-12-12 — `engine/domain-add` and `s4/enroll` merged to `main` (not deployed)

Connor: "work through the conflicts and merge". Merged in the worktree `photonvox-wt/integrate` (branch `integrate/s4-domains`) onto `main`
at aee07d4: `engine/domain-add` (c95039a) first, cleanly, then `s4/enroll` (f65eb80). Nothing on staging or production was read or changed.

- **Conflicts, each resolved keeping both sides:** `manage.py` (the docstring lists A1's gateway commands and s4's `set-sip-access` and
  `gdms` commands; imports; A1's `_instance`/gateway helpers beside s4's `_gdms`; `main` takes both `make` and `gdms_client`; the command
  branches of both), `models.py` (A1's app tables and s4's GDMS and phone tables), `main.py` (both routers), `worker.py` (the docstring),
  `web/nginx.conf` (`camera=(self), microphone=(self)`: the scanner and the browser softphone), `App.tsx`/`shared.test.tsx` (both "not
  built yet" pages gone: My phone is A1's, Phones is s4's), `types.ts` and `app.css` (both sets), the route and table lists in
  `test_tenants.py`, `test_site_scope.py`, `test_rls.py` (`gateway_push` and `gdms_connection` both system-only), `check_critical.py`
  (all four new critical modules), this log, and DEPLOY.md.
- **Migrations:** 0017 (phones) now revises 0011; one head (0001 … 0010 → 0011 → 0017). A test now checks there is one head, and the
  downgrade test to 0010 covers 0017's tables too. A migration merged after this revises 0017, whatever its number (Step 5's 0015/0016).
- **vox-agent:** 0.4.0 (engine/domain-add's; main had 0.3.0). The next change to the agent is 0.5.0.
- **DEPLOY.md:** one sequence. "Adding a domain to an engine" and its R1-R2, P1-P9 stay; Step 4's demo steps 9 and 10 (the staging
  rehearsal of `--defaults` and the manual seeding on CT 600) are now P2-P7 (the scoped write role, vox-agent 0.4.0, the switch) and P8
  (`manage add-domain`); its rollback is `manage unpublish`, then `manage remove-domain`. The write-role change is now needed for the demo
  (`add-domain` needs its `v_domains` grant).
- **Tests on the merge:** API full suite on LXC 800 1900 passed, 8 skipped, with coverage 99% and every critical module at 100%; API unit
  1429; vox-agent 127 at 100%; simulator 17; engine scripts 133 (1 xfail); vox-gateway and its 100% gate; `@photonvox/calling` 1009; web
  492 (98.78 / 92.27 / 98.25 / 99.41) and its build.
- Still says `seed-domain` (A1's files, left for A1): `engine/staging/prove-apps.sh` and A1-PLAN's L2 #16 list it among the checks done
  by hand; with 0.4.0 there is no `seed-domain`, so that check has nothing left to run.

## 2026-12-12 — A1 on staging: M1 reached, M2's proofs pass but one; Step 5 WP4-WP5 merged

Connor: keep going while he is away; CT 610 restarts are fine for a few days. All work below is on CT 610 (staging) and LXC 800; production
was neither read nor changed. A separate session (Step 4) merged its work to main the same morning; the two coordinated by message
(migration numbers, CT 610's agent update, SIPp/port 5071 windows).

- **L1 (M1, 9/9):** the first calls through the real vox-gateway: echo (Opus, DTLS-SRTP, tone back, 0 lost), browser to desk phone and back.
  Installed on CT 610: the A1 firewall lines, Opus, the `apps` profile (started without a FreeSWITCH restart), coturn, vox-gateway,
  vox-agent's gateway secret. Details and numbers: SPIKES §2f.
- **L2 (M2):** proofs 1-13 pass on staging except one: browser and desk phone both ways, outside calls (caller ID in Remote-Party-ID),
  browser to browser, ring together (both orders), blind and attended transfer, park and pickup with the slot from the gateway, sign-out
  within seconds (20 tries), calls with vox-api stopped, where calls ring (app only, desk only, voicemail, unreachable), a page never rings
  an app, relay through coturn over UDP, TCP and TLS, the gateway's refusals, call classes. **Open:** a blind transfer of an answered call
  to a premium number is refused by the engine (nothing reaches the upstream) but the gateway tells the device it worked (it answers on the
  REFER's 202): P6b fixes it. Proofs 14-16 are by hand or operational, still to run.
- **Found by running on staging, all fixed:** Connor's guard drops SIP ports 5060-5099 to 127.0.0.1 (apps profile moved to 5190/5191);
  Chrome refuses FreeSWITCH's answer under max-bundle (balanced now); the apps profile advertised the LAN address (ext-sip-ip); the
  webrtc check's codec pattern; **CT 610's /tmp was 755 since the demo-sim install on 12-10** (apt broken; demo-sim.sh fixed, staging-check
  checks it); **park and transfer took the domain from the dialog, which is 127.0.0.1 on a call FreeSWITCH sends to the device** (they use
  the line's domain now; the slot then reached the device); FusionPBX's valet park fills the lot ~3 s after the transfer (park waits 6 s in a
  9 s budget); harness issues (Chrome's Local Network Access, desk calls from the providers address, coturn's test-certificate pin, a bare
  `wait`, SIPp's instant answer winning races). **Also found and fixed in review before staging:** an emergency call could be parked or
  transferred away (refused now), a slot claimed by the wrong park when two overlap.
- **Merged to main:** P9b, the park fix, L1/L2 fixes, Step 5 WP4 (migration 0015 now after Step 4's 0017; one head) and WP5 (the collector
  as its own `monitor` service). **The next production deploy starts that monitor service**, and deploy.sh waits for it to be healthy;
  OPS_ALERT_EMAIL must be set in production's .env first (STEP5-PLAN §9).
- **Slips:** `hupall` was run once more on CT 610 (a filtered one, for a test call); `uuid_kill` only from now on. The demo carrier
  container was stopped during proofs (port 5071), restarted after each run.
- **Running:** A1 P6b (transfer result, fakefs realism, link-failure logging) then P11 (presence); Step 5 WP6 (customer pane).

## 2026-12-12 — fixes after the merge review (branch `fix/post-merge`, merged to `main`; not deployed)

Four findings of the review of the s4/enroll + engine/domain-add merge (2da12ab). Nothing on staging or production was read or changed.

- **DEPLOY.md, Step 4's sequence:** `manage add-domain` needs the phone system to exist in PhotonVox, and nothing before it created one.
  New step 10 creates it (Phone system → Start, or `POST /tenants/<org>/phone-system`; `manage show` now prints its domain); add-domain
  is step 11 (P8), build and publish step 12, enrollment 13, GDMS's push 14. P1 and step 5 now agree that adding domains is refused until
  P7 (the switch), not "until P8" / "until step 9".
- **A1's database kill switch:** `alembic downgrade 0010` also drops Step 4's 0017 tables (GDMS records, phones, enrollments) and Step 5's
  0015, since the chain is 0010 → 0011 → 0017 → 0015. A1-PLAN §16 and DEPLOY.md (step 5) now say so: A1 is switched off by its non-schema
  switches; never a downgrade to undo one step. The migration test's docstring no longer calls the downgrade production's rollback.
- **`manage unpublish`** now does what `demo remove` does for the app: on an engine with a gateway, the domain is deleted from the gateway
  first (its devices told to sign out); then, after the engine rows, every link ends, every device is signed out (`user_removed`, actor
  `unpublish`) and every waiting pairing code is canceled (`hooks.unpublished`), and the phone system is due (its registry empties). A
  republish brings none back. Test: `test_unpublish_takes_the_domain_off_the_gateway_and_ends_the_app_lines_with_it` (gateway up and down).
- **ARCHITECTURE.md** no longer says a new domain is seeded by `upgrade.php --defaults`: PhotonVox adds it itself (`domains.add`).
- **Tests:** API full suite on LXC 800 (`photonvox-test-fix`), all passed (7 skipped), coverage 99%, every critical module at 100%.

## 2026-12-12 — HUEPC: the 911 route managed, the standard features without listen-in (branch `huepc/managed-911-features`; not merged, nothing run on live-a)

Connor approved both changes for Hickory Church ("Please do", "Please add them"). Built from `main` at 2da12ab, proved on the restored
copy of live-a (scratch engine `vox-scratch-huepc` on LXC 800, from the day's real backup, internal network, HTC gateway off). CT 600,
production's PhotonVox, staging (CT 610) and DNS were not read or changed. Production steps: docs/DEPLOY.md, "HUEPC: the 911 route managed,
and the standard features" (H0-H6); what they do and what was proved: docs/ENGINE.md, "HUEPC: the 911 route and the standard features".

- **Found first: the hand-built Emergency-911 (order 5) never takes a call** (**corrected by the review below: it is skipped on a first
  hunt but takes 911 and 9911 on any transfer within the domain**). It tests `${user_exists}`, set by FusionPBX's global
  `user_exists` dial plan at order 10, after it. FreeSWITCH's own dial plan log on the copy, for a loopback call and for a SIPp phone's
  INVITE: 911 and 933 go to PhotonVox's `photonvox.emergency` (the emergency caller ID), **9911 to nothing (480)**. Since the protections
  (2026-11-14) PhotonVox's route has carried HUEPC's 911. The drill's `route_read.py` and PhotonVox's `compare.outbound` read the dial plans
  as if `${user_exists}` were known from the start; `compare.outbound` now models the order (`USER_EXISTS_ORDER = 10`). Not fixed on the
  engine: the options for 9911 are Connor's (ENGINE.md).
- **Change 1 (code):** hand-built dial plans kept exactly as they are (`fusionpbx.Adoption.kept`; `manage import-routes`,
  `import-routes-apply`, `import-routes-undo`). Kept in the adoption, not a version's document, so every version's build carries them and no
  undo ever deletes them; a publish puts a changed or removed one back; drift compares them as PhotonVox's own. Emergency-911 is represented
  as it is (not swapped onto the generated route, which differs: order, numbers, the number sent, the caller ID; table in ENGINE.md).
- **Change 2 (code):** `app/engine/features.py` (critical, 100% branch): FusionPBX's standard dial plans a domain lacks, from the reviewed
  contract, through PhotonVox's writer, guarded like add-domain (agent `backup` + `cache/delete`, conflicts refused before any write, a
  backup, one transaction fingerprinting every other domain and the domain's own rows, read back against the contract, undone on failure);
  `remove` is its undo. `defaults.EXCLUDED` (9 of 32, explicit, reviewed by name in a test that also scans every dial plan for eavesdrop,
  intercept, conference, recording and digit-binding applications): eavesdrop, intercept-ext, group-intercept; and, not sure so out:
  user_record, record_all, nway_conference, conf-xfer, bind_digit_action, provision. HUEPC gets 22 (it had `recordings`).
- **New domains changed (for Connor):** add-domain writes the same 23 (it wrote all 32, eavesdrop and both intercepts **on** until the
  first publish switched them off). The document's eavesdrop/intercept switches then have nothing to switch on a new domain.
  `remove-domain` still takes all 32 off a domain added before. The drift check now lists a listen-in dial plan found in a domain (added by
  hand or by `--defaults`) unless the document manages it.
- **Proved on the restored copy** (`engine/scratch/huepc_proof.py`, PhotonVox's record of HUEPC made again from the engine and proved exact:
  its build is the engine's 127 rows): Change 1: 0 rows written with the route kept (all 119 tables identical); deleted by hand → drift
  `missing` 13 → publish inserted 13 → drift 0; edited by hand → `changed` 2 → publish updated 2 → drift 0; only FusionPBX's dates differ.
  Change 2: exactly 22 dial plans and 178 details added in HUEPC and nothing else changed in any table; the new rows are the contract minus
  the excluded and `recordings` (read as photonvox_ro); drift 0; rerun "already added"; removed → every row of every table as before. Both
  again under the scoped write role (`gate-rw-scope.sql` applied to the copy, then undone). Calls (SIPp phones, FreeSWITCH's log): 101 and
  102 call each other; voicemail answers and a message is stored; `*97`, `*925`, `*8102`, `*75` answer; park `*5900` → `*5901` picked up
  from the other phone; `*33102`, `**102`, `*8` reach no dial plan; 911 and 933 attempted only on the copy and only after a guard
  (`emergency-attempt.sh`, kept out of git on the runner in `~/vox-huepc/lxc800-scripts/`: internal network, no gateway loaded or on,
  only the two SIP profiles) selected
  `photonvox.emergency` and failed inside FreeSWITCH (INVALID_GATEWAY), the same caller ID before and after; the post-publish check through
  vox-agent 0.4.0: 7 of 7.
- **Not changed, for Connor:** live-a's global `intercept-ext-polycom` (`*97<ext>`) and `nb-conference` (`*30<digits>`) are enabled and
  reach every domain (the review below: so the standard features were not "without listen-in" for HUEPC; Connor's command is DEPLOY.md G1). FusionPBX's own quirks in what HUEPC gets: `*800<ext>` is shadowed by page-extension; wake-up says
  `time_zone_offset=-7`; four features ask for a random PIN nobody has been told.
- **Tests:** API full suite on LXC 800 (`photonvox-test-huepc`) with coverage 99%, critical modules at 100% (`features.py` added); API unit,
  agent, simulator and engine scripts pass.
- **The restored copy afterwards** (left running, FreeSWITCH up on 172.31.64.10): every row of all 119 tables as at the start (a full
  snapshot diff: none; Emergency-911's FusionPBX dates put back by hand after the put-back tests; the test voicemail message and its file,
  and the 37 call-record files of the test calls, removed; the drill's own message in box 105 left as it was and kept out of every
  comparison). The proof's vox-agent copy, its backups and log, the snapshots and the scoped role's files removed; the scoped role itself
  undone (no policy, no managed list, no `v_domains` grant). Different from the restore: FusionPBX's regenerable cache files (12 entries
  made by the calls, the domain's dial plan entry cleared), FreeSWITCH's log and its runtime databases (registrations, which expire).

## 2026-12-12 — HUEPC branch: the review's findings fixed (branch `huepc/managed-911-features`; not merged, nothing run on live-a)

A review of this branch and of the s4/enroll + engine/domain-add merge found 16 things; the merge's four are fixed on `main` (`fix/post-merge`,
its own entry). These are fixed here and re-proved on the restored copy of live-a (`vox-scratch-huepc`, internal network, no gateway
loaded or switched on). CT 600, production's PhotonVox, staging (CT 610), PhotonID and DNS were not read or changed.

- **Emergency-911 carries 911 on a transfer (the earlier "never takes a call" was wrong).** On a first hunt `${user_exists}` is still empty
  before FusionPBX's order 10; on a re-hunt within the context it holds `false` from the hunt before. Proved on the copy with loopback calls
  as 101 and FreeSWITCH's dial plan log (`transfer-attempt.sh`, guarded like `emergency-attempt.sh`; INVALID_GATEWAY, nothing sent): 911 →
  `photonvox.emergency`; then `*870` (redial) → transfer 911 → **Emergency-911**; `*67911` → **Emergency-911**; `*679911` → Emergency-911
  (sent as 911); 9911 → nothing. Fixed: `compare.outbound` reports both hunts and includes the engine's global dial plans;
  `fusionpbx.emergency_read` fails a publish whose kept dial plan takes 911/933/9911 before the emergency route; `import-routes` refuses
  such a dial plan (so H1-H3 are replaced by Connor's decision, DEPLOY.md E1-E3); retiring is now additive (`protect-apply` of one more
  dial plan used to replace the list, so the next publish would have deleted November's five), and `protect-unretire` is its undo. The
  recommended option proved on the copy: retired → the publish updated 1 row (127 unchanged), the post-publish check 7 of 7, drift 0, and
  911, `*870` after 911, `*67911` all took `photonvox.emergency`; unretired → watched again, nothing written, drift `hand_built_changed` 1
  until the one-line switch-on, then 0. ENGINE.md, DEPLOY.md and the entry above corrected.
- **Listen-in through the engine's global dial plans:** live-a's `intercept-ext-polycom` (`*97<ext>`, no PIN) and `nb-conference` (`*30<n>`)
  reach every domain. Proved on the copy: `*97102` ran `intercept.lua 102`, `*3012` joined conference 12. `intercept.lua` also intercepts
  any call whose uuid an INVITE's `X-intercept_uuid` header names (read from the source; not exercised). DEPLOY.md G1 is Connor's command to
  switch both off; run on the copy: afterwards `*97102` and `*3012` reach no dial plan, `*97` still reaches voicemail. The drift check lists
  enabled global listen-in dial plans (`engine_listen_in`, from `defaults.REACH_IN`), and `watch-outside` now covers every dial plan in
  context `global` or `${domain_name}` (G2 takes its baseline after G1). `huepc_proof.py reach-in` reads which dial plan takes each
  listen-in code (it agreed with the calls before and after); `ab_calls.py` probes `*97302` and `*3012` (not rerun: it needs the `ab` engines).
- **Drift and the standard dial plans:** they are in no build, so nothing compared them (call-limit switched on by hand would make 911
  busy). `service.standard_drift` compares each standard dial plan under PhotonVox's ids with the contract (not the PINs), a difference
  marks the phone system changed. Copy: call-limit on + a default_caller_id detail edited → `standard_changed` 2; removed and added → 0.
  Drift also lists all nine EXCLUDED dial plans when found in a domain (it listed only the three listen-in ones).
- **The write role's policies check what runs where** (`gate-rw-scope.sql`): a dial plan only in its domain's context, `public` or its own
  `conf-xfer@` context; details, menu options and group members only under a parent of the same domain; a number never another domain
  holds (last ten digits) and pointing only to its own domain's dial plan. The writer checks the same before writing (`writer._scoped`),
  and `kept_rows` checks the context. On the copy: `gate-rw-scope.sh apply` → 31 `ok` (11 new), a second apply refused, `undo` clean
  (`function 0` too); the publish (0 written, 140 unchanged) and add/remove of the standard features ran under it.
- **Kept rows:** never a dial plan changed since the takeover (its hash and its details' hashes must match the watched ones: on the copy an
  edited Emergency-911 was refused so), never one holding a PIN or password (`recordings` refused on the copy), never another context.
- **The undo's outcomes:** `features._undo` and `domains.undo` now say "undone" when the delete committed and only the cache clear or the
  agent call failed afterwards (naming the cache entry, or that vox-agent was not told); "stuck" only when the delete failed, and DEPLOY.md
  H6 no longer offers the whole-database restore first.
- **Races:** every publish and the operator's adoption-changing commands (`import-routes*`, `protect-apply`, `protect-unretire`, `readopt`,
  `watch-outside`) take the phone system's row lock (`service.lock`, `FOR NO KEY UPDATE`); a test shows a publish waiting for an
  import-routes-undo and building from what it committed. `remove-standard-features` refuses a domain add-domain made. The feature
  conflict check includes the engine's global dial plans (a new one ordered before a global that would take its code) and is read again
  inside the write's transaction; on the copy HUEPC still has no conflict (22 to add, 178 details).
- **Tests:** API full suite on LXC 800 (`photonvox-test-fix`): 1954 passed, 8 skipped, coverage 99%, every critical module at 100%; API
  unit 1447 passed (local); engine scripts 130 passed, 4 skipped. Not rerun: `ab_calls.py` (its `ab` engines are not up) and the drill.
- **The restored copy and the unsealed backup removed** (the review: DEPLOY.md P9 says an unsealed one-off is deleted after; it held HUEPC's
  real SIP passwords, CT 600's WireGuard key and the live vox-agent secret): `scratch.sh down huepc`, the `vox-scratch-huepc` network,
  LXC 800's `/root/vox-drill-real` (dump and file tar), and on the runner `~/vox-drill/engine-fusionpbx-20261212T041524Z` (dump, tar,
  MANIFEST) and `huepc-export-drill.json` (its dial plan XML held a production PIN), `~/vox-huepc/state*.json`, `diff-pre-f-post-f.json`,
  the proof's agent secret and parameters, and `~/huepc-proof/recon.json`. Kept (secret-free, mode 600 in 700 folders): the drill's
  timings, hashes and coverage text, and the proof scripts. A new restored copy needs P9's sealed backup and its key, or Connor's go.

## 2026-12-12 — HUEPC branch merged to `main`, the drill cleaned up, Connor's runbook (not deployed; nothing run on production)

- **Merged:** `huepc/managed-911-features` (0ac0de7) into `main` (e69aea2, an ordinary fast-forward push). Conflicts: `manage.py`'s usage
  text (the branch's commands kept, `show` prints the domain as on `main`), DEPLOY.md's Step 4 list (`main`'s order kept: step 10 creates
  the phone system, add-domain is 11; it now says 23 standard dial plans), BUILD-LOG (both entries kept). Tests on the merge: API full
  suite on LXC 800 (`photonvox-test-land`) passed with no failure (7 skipped), coverage 99%, every critical module at 100% (`features.py`
  among them); API unit 1596 passed (3 skipped); vox-agent 127; simulator 17; engine scripts 130 passed, 4 skipped; inventory parsers and
  the LXC 800 guards pass. Not rerun (unchanged by the branch): vox-gateway, `@photonvox/calling`, web.
- **Cleanup:** the restored copy of live-a, its network and the unsealed backup on LXC 800 and the runner were already removed by the fix
  run (BUILD-LOG above; checked: no container, network or volume of it on LXC 800, no `/root/vox-drill-real`, no backup file on the
  runner). Shredded now: the rest of the runner's `~/vox-drill` (the drill's metadata, table hashes, the 911 route read and HUEPC's
  coverage text, which named customer rows) and the derived JSON in `~/vox-huepc`; their counts and timings are in ENGINE.md ("The drill
  with live-a's real data"). Kept: the scratch image, the proof scripts (no secrets). ZFS and LVM thin keep deleted blocks, and NAS
  snapshots may hold the dump: for Connor. Worktrees removed: fix-merge, huepc, integrate, engine-domains, s4-enroll, land.
- **Connor's runbook** (DEPLOY.md, first section): one ordered sequence from the deploy to the demo's enrollment, each step with its
  command, expected output, undo, read-only or not, and tonight or a quiet hour. New in it: the deploy's undo is not a plain redeploy
  (the old commit's `migrate` fails on a database at 0015; not rehearsed), `OPS_ALERT_EMAIL` before the deploy, a read of CT 600 for
  anything left by the drill, and the proposed nightly sealed engine backup (`engine/live/vox-engine-backup.cron`, not installed).

## 2026-12-12 (later) — A1 complete on staging; Step 5 through WP8

- **Merged and pushed:** A1 P6b (transfer results from FreeSWITCH's NOTIFY), P11 (presence; vox-agent 0.5.0), P6c (an emergency call
  never waits behind another request of its device; `confirm-blind-transfer` on the `apps` profile; stale presence), P12 (security review
  with fixes: connection caps before the WebSocket upgrade, coturn's nat lines; `docs/GATE-A1.md`, `docs/OPERATIONS.md`, DEPLOY.md's
  "Proposed for GATE A1a" with `engine/live/` proposal files); Step 5 WP6 (customer pane), WP7 (alerts, migration 0016, off by default),
  WP8 (phone level). Migrations: 0011 -> 0017 -> 0015 -> 0016, one head.
- **Staging (CT 610), final build vox-gateway f9724c1112f2, vox-agent 0.5.0, the `apps` profile with confirm-blind-transfer:** M1 9/9;
  **M2 proofs 1-13 and 16: 49 of 49 in one run.** Rollback checked by hand. Presence: the app leg reports `presence_in_domain` true.
- **Still by hand (GATE A1):** proof 14 (limit_max, ICE restart), proof 15 (the web softphone against the real gateway, needs dev PhotonID
  sign-ins), SIGTERM drain, `set-gateway off`, the 200-device swarm, L3's desk/carrier legs.
- **Decisions for Connor** are collected in `docs/GATE-A1.md` §4 and STEP5-PLAN §9 / WP7's open items (alerts mode, OPS_ALERT_EMAIL,
  Hickory's alert recipients, phone_or_site mail timing, extension 112, the suite-wide Go pin).
- LXC 800's disk is at 90% (other products' images and build cache; this work cleans its own test images after each merge).

## 2026-12-12 (night) — Step 5 staging verification started: S1-S4 done, S5 paused

Details in docs/STEP5-STAGING.md ("Run notes"). Staging had **pinging off** (no `all-reg-options-ping`), so S3 inserted it with
`ping-mean-interval=15` (rescan, no restart). S5's phones needed host networking on LXC 800 (Docker's routed network blocks inbound
and staging pings the REGISTER source port for NAT'd-looking private addresses). Four of six test phones work and the monitor's Main
office reads ok; the two Annex phones vanish from the profile's registration list ~30 s after registering (unexplained). S5-S10 not run.
The Step 4 session was told what runs on CT 610; its guard and 0.5.0 operations line are untouched.

## 2026-12-12 (night) — HUEPC: 911 with a 9, Emergency-911 retired (branch `hickory/prefix-911`; not merged, nothing run on live-a)

Connor approved both ("Please go ahead", "Please do") and said the 9 must never be required ("If they dial a valid number, it should go out").
Built from `main` at a921d18 in `photonvox-wt/p911`; proved on a scratch engine holding a copy of HUEPC's domain (`vox-scratch-p911`, a closed
network on LXC 800; the pg_dump of 2026-11-13 23:59 whose HUEPC rows match November's fingerprints; the history replayed with today's code).
CT 600, production's PhotonVox, CT 610 (A1's Step 5 verification was running there), DNS and GDMS were not touched. What it does and the
before/after table of every form: docs/ENGINE.md, "HUEPC: 911 with a 9"; production steps: docs/DEPLOY.md, step 13 and E1-E3.

- **The design is the site's `outside_prefix: "9"`, not a new list.** The compiler already writes the prefix as an optional `^(?:9)?` on every
  outbound route, so it never requires a 9 and a number dialed without one routes exactly as before (9,208 strings checked, both prefixes; and
  FreeSWITCH's own log for 57 forms). The earlier agent's warning meant "also accepts a 9". 9 + number (480 before, by the takeover's routes
  and the hand-built ones) now goes out as the number; 9911 and 9933 reach `photonvox.emergency`.
- **Code:** `manage protect` / `protect-apply` take `--outside-prefix <8|9|none>` (`--site`): the draft's site prefix (refused when an extension
  starts with an 8; a 9 can never start one); the dry run prints `would_write` (every row, one by one), `forms` (55 forms, before and after) and
  `emergency`; naming a dial plan already retired is no change (the retired row keeps its switched-on copy). `compare.FORMS`, `forms_diff`,
  `takes`, `emergency_live`; `fusionpbx.taken_by` and `emergency_read` now check the habit forms 8 and 9 the site does not declare.
- **A new post-publish read of the engine's own dial plans** (`emergency, live read`; adopted and protected domains): 911 and 933 and each
  declared form, from every enabled extension, on a first hunt and on a transfer, must be taken by `photonvox.emergency` alone, sending exactly
  911 or 933. It refuses a publish that leaves Emergency-911 on (the plan's own read passes it): proved on the copy. **Consequence for Connor:**
  from the deploy until E2-E3 is done (and again after an undo), a publish of HUEPC is refused; nothing publishes it. (Revised the same night after
  the review: the read now runs before the write, so the refusal writes nothing; see "Review fixes" below.)
- **Proved, closed network, FreeSWITCH's dial plan log, SIPp phones registered:** before/after for 57 forms (all without a 9 identical; the 9
  forms where the rest goes; 911 by transfer now `photonvox.emergency`); the dry run wrote nothing (119 tables identical) and named 10 rows,
  the rows the publish then changed (checked by the script); apply, publish and the drift check run twice without change; undo (unretire,
  republish, the one command): every table as before but for dates, every form as before; the prefix without the retirement refused by the
  live read (this run: "2 of 13 checks"; since the review fixes the read refuses before the write: "2 of 4"), nothing changed; the change again
  after the undo: the same.
- **Not changed, found:** no seven-digit route (before or after; 724 needs ten digits), 211/511/811/411/611 not routed (decision 33), 9 before an
  extension or the menu is not routed.
- **Tests:** `tests/unit/test_prefix911.py` (the optional-prefix property, the read, the commands, the rows named), `engine/tests/test_prefix911.py`
  (the script's reading of FreeSWITCH's log, its guard, the undo command in DEPLOY.md is the one the script runs), API tests in
  `tests/api/test_takeover.py` (the whole change on a fixture engine, the refusal, the undo) and `test_scratch_prefix911.py` (the proof's test).
- **Cleaned up:** the engine, its network, the dump copy, the snapshots (with SIP passwords), the test database and image on LXC 800; the
  customer data copies on the runner stay only in `~/backups` and `~/vox-takeover` where they were. Kept: the scripts, the results (no secrets).

### 2026-12-12 (night) — HUEPC 911 with a 9: the review's nine findings (same branch, `hickory/prefix-911`)

An independent review of the branch upheld nine findings; all are fixed or answered here, and what touched routing was proved again on a scratch
engine (a fresh `vox-scratch-p911`, the same 2026-11-13 dump, closed network, nothing dialed; 15 of 15 held; the results are kept in
`~/vox-p911/results/`). CT 600, production's PhotonVox, CT 610 (A1's Step 5 verification) and DNS were not touched; the one read of CT 610 was a
list of its domains, dial plan names and gateway names (read only), to see whether its HUEPC copy could stand in for the dump: it could not (it
already holds PhotonVox's routes).

- **readopt dropped the protections flag and the prefix (medium):** `takeover.with_draft_settings` carries the flag and each site's prefix from the
  draft into the importer's fresh document (refused when an extension now starts with the prefix), and a retired dial plan is no longer listed
  as a watched extra after a readoption. Tests: `test_a_readoption_keeps_the_protections_the_prefix_and_what_was_retired` (publish after it: the
  emergency reads run, Emergency-911 and the earlier five stay off) and the unit tests. Not done: the finding's last idea, failing a protected
  publish when the draft was protected and is published unprotected: `republish` of the takeover's version (an undo) is exactly that.
- **The emergency read could pass without evaluating a plan (low):** for a dial plan about the number, a condition on a field the read cannot value
  now counts as holding and the failure names it, a dial plan that continues is read like any other, and a domain with no enabled extension fails.
  **The run found the finding's literal fix wrong**: applied to every dial plan it refused the real copy's publish at 8911 (FusionPBX's standard
  `call-forward-all` gates on `${forward_all_enabled}` and names no number), so it applies to dial plans about the number only (`compare._names`).
- **The scratch verdict accepted any wrong "9 ..." route (low):** the script now requires the six unrouted 9-forms to be exactly the documented list
  and each changed 9-form to go where the number without the 9 goes. Tests in `engine/tests/test_prefix911.py`.
- **A failed E3 did not put the version before back in full (medium):** true, and not new code to fix: the restore writes the version before from the
  adoption as it now is, which already retires Emergency-911. DEPLOY.md's E3 says so now (three cases, by the error's last words, with what each
  leaves), and a proof retires Emergency-911 and then fails the publish after its write (the cache clear): the copy ends with Emergency-911 off and
  the old routes, one row different, four re-entering forms different (docs/ENGINE.md, "Proofs"). Also in `tests/api/test_takeover.py`.
- **The live read made every HUEPC publish a write, fail, restore (medium):** the read now runs first, on the rows the write would leave
  (`app/engine/live911.py`); a refusal writes nothing and clears nothing, and the second read after the write stays as the proof of what the engine
  holds. The runbook says what remains true: from the deploy until step 13, and again after an undo, HUEPC's publishes are refused (the undo is not a full
  return to before step 3); step 16 follows step 13. Whether to soften that is Connor's decision (below).
- **protect-apply after an undo recorded the off row (low):** `protect` and `protect-apply` refuse a dial plan that is switched off on the engine and
  not already retired, saying to switch it on first. Test: `test_protect_apply_after_an_undo_waits_for_the_switch_on`.
- **The undo needed the pre-E3 version, never recorded (low):** E3's first line is `manage show`, the undo reads `published_version` from that file,
  and `manage republish` refuses a version that is not `ready` or `superseded`.
- **Docs cited numbers no log held (medium):** the run kept its files; `facts` in `results.json` and the test's assertions now cover 13 checks and
  their kinds, the refusal's error, the drift's five lists, 119 tables, 55 forms (13 changed, 42 unchanged), 57 placed (16 differ, 41 same). The "2 of 13"
  of the first run is "2 of 4" now (the read is made on its own, before the write). ENGINE.md says which run holds which number.
- **The 911-deciding evaluator was outside the CRITICAL list (low):** `app/engine/compare.py` and the new `app/engine/live911.py` (the read's rows,
  moved out of `service.py` so the list can hold it) are on `check_critical.py`'s list, and BUILD-GUIDE §7 names them.
- **Tests:** unit (`test_prefix911.py`, 8 new), API (`test_takeover.py`, 7 new), the proof's test and the script's tests. With the readoption,
  the switched-off check, the refusal before the write, the republish check, the assumption and the empty-domain rules taken out together, the new
  tests for them failed (the failed-E3 one pins what happens and passes either way).

## 2026-12-13 — HUEPC: the N11 numbers (branch `hickory/n11`; not merged, nothing run on live-a)

Connor (2026-12-12): "Please go ahead and add the N11 numbers. No need for 7 digit dialing." 211, 411, 511, 611 and 811 are dialable from
Hickory's phones, with a 9 optional in front like every route. Built from `main` at 5454204 in `photonvox-wt/n11` (a first builder was interrupted
mid-work; its uncommitted files were read in full, kept where right and finished). Proved on a scratch engine holding a copy of HUEPC's domain
(`vox-scratch-n11`, a closed network on LXC 800; the same 2026-11-13 dump and replayed history as the 911 proof). CT 600, production's PhotonVox,
CT 610, DNS and GDMS were not touched; LXC 800 got only this engine, its SIPp phones and its test image (all removed). What it does, the design
questions and the before/after table of all 61 forms: docs/ENGINE.md, "HUEPC: the N11 numbers"; production steps: docs/DEPLOY.md, step 13 and E4;
ARCHITECTURE decision 34.

- **Design (docs/ENGINE.md has the reasons):** a document switch, `calling.information`, off by default, an owner's change to switch on
  (`policy.widened`); when on, one more outbound route, `photonvox.information` (order 115, after emergency, block and service, before national),
  the pattern of the five behind the optional prefix, sent as the three digits through the service upstreams, needing the `service` extension
  class so that no extension row changes. Not folded into `photonvox.service` (always on): 411 is typically charged per call and the spend breaker
  is not built. New phone systems get it off; HUEPC's is switched on by the change. A readoption keeps it.
- **Code:** `compiler/classes.INFORMATION`, the route in `compile.py`, `Calling.information` (and `contract/phone-system/schema.json`),
  `policy.widened`, the engine builder's order table (the information route does not move any other route's order, so no other row changes),
  `takeover.with_information` and the flag through `protect_preview`, `protect_apply` and `with_draft_settings`; `manage protect` and
  `protect-apply` take `--information <on|off>`; `compare.FORMS` lists all ten forms (the five, each with a 9).
- **The proof (`engine/scratch/n11.py`, `api/tests/api/test_scratch_n11.py`; 19 of 19 held):** the runbook's one change (the 9, Emergency-911
  retired, the N11 numbers): the dry run wrote nothing; it named 28 rows (10 changed, 18 new) and 59 forms (23 changed, 36 unchanged), which are the rows
  the publish changed (0 others in 119 tables); 61 forms placed: 26 differ (the 911 change's 16 and the ten N11 forms), 35 are the same; 911, 933, 9911
  and 9933 take the emergency route, drift 0, the second publish wrote nothing; the undo (with Connor's one command) left every table and every form
  as before. The staged way (the 9 alone, then the N11 numbers alone: 18 new rows, exactly the ten forms; then undone by republishing the version
  before) ended in the same engine as the one change, row for row.
- **Found by reading the first builder's work:** its proof script was a bare copy of the 911 one (the old scenario, a missing test, the wrong
  password folder: the restore script now takes the folder); the dry-run comparison used sets and would have hidden a missing detail row, so it
  counts; the refusal and failed-E3 stages of the 911 proof were left out here on purpose (the code paths are unchanged and the information
  route is off in them).
- **Cost note for Connor:** 411 is usually a per-call charge from the carrier (HTC's terms not looked up) and nothing counts it; directory
  assistance can connect onward to a number that PhotonVox's block list never sees. Whether HTC takes any of the five as three digits is not known:
  nothing was ever dialed to HTC from PhotonVox (the same for 988, 711, 311). DEPLOY.md has a suggested check (211 and 811, not 411, not 611).
- **Not done:** seven-digit dialing (not wanted); a per-number switch for 411 alone (one switch for the five; a small change if wanted); a
  toggle in the app (the Calling settings have no page there; an owner's draft edit or the operator command sets it).

## 2026-12-13 — 411 on its own switch, off for now (branch `hickory/n411`, from main at ec3a52a; not merged, nothing run on live-a)

Connor (2026-12-13): "Split 411 onto its own switch, off for now." 411 (directory assistance, usually billed per call, can connect onward past the
block list, no spend breaker yet) is now `calling.directory_assistance`, default off, off for Hickory; 211, 511, 611 and 811 stay on
`calling.information` (Hickory: on, as E2 already says). Built in `photonvox-wt/n411`; proved on a scratch engine holding a copy of HUEPC's
domain (`vox-scratch-n411`, closed network on LXC 800, the 2026-11-13 dump). CT 600, production's PhotonVox, CT 610, DNS, GDMS and PhotonID were not
touched; the engine, its SIPp phones, test database and image, and the dump copy on LXC 800 were removed; only `results.json` and the table are kept.

- **Design (docs/ENGINE.md has the reasons):** 411 is a **route of its own**, `photonvox.directory`, FusionPBX order 116 (between information 115
  and national 120), not a pattern added to the information route: each switch is then "its dial plan exists or not", toggling 411 rewrites no
  row of the information route, and the order table gains one entry that moves no other route (the international routes' order skips both).
  `classes.INFORMATION` is now 211, 511, 611, 811; `classes.DIRECTORY_ASSISTANCE` is 411.
- **Migration rule:** nothing was ever published with `calling.information` on, so nothing is migrated: the new switch is off, and a draft or version
  that says `information: true` means the four, never 411 (its next publish drops 411 from the information pattern; a unit test pins it).
- **Code:** the field and the contract schema, the compiler loop over the two switches, `policy.widened` (two lines, each an owner's change), the
  order table and the international order, `takeover.with_directory_assistance`, `with_draft_settings` (keeps each switch, makes neither up),
  the flag through `protect_preview` and `protect_apply` (a `directory_assistance` key only when given), `manage protect` and `protect-apply`
  take `--directory-assistance <on|off>` (`protect_options` returns five values), the audit record.
- **The proof (`engine/scratch/n411.py`, renamed from n11.py and extended by three stages, `api/tests/api/test_scratch_n411.py`; 25 of 25 held):**
  with `--outside-prefix 9 --information on` and 411 off: 211, 511, 611, 811 (with and without a 9) go nowhere before and to
  `photonvox.information` sending three digits after; 411 and 9411 are "no route, 480" before and after; 61 forms placed, 24 differ (the 911
  change's 16 and the eight), 37 the same; 911, 933, 9911, 9933 on the emergency route; undo exact (0 rows differ, every form as before); drift
  `[]`; second publish wrote nothing. Then the staged way, 411 on top (E5: 18 new rows all `photonvox.directory`, none of the information route,
  exactly 411 and 9411 changed), 411 undone (0 rows differ), the information numbers undone (0 rows differ), and both switches given together
  from the 9-only state ending row for row where the two steps did.
- **New dry-run numbers:** E2 (Hickory) 28 rows (10 changed, 18 new), 59 forms 21 changed / 38 unchanged (was 23 / 36); E4 18 new, 0 changed,
  8 / 51 (was 10 / 49); E5 (new) 18 new, 0 changed, 2 / 57; both on: E2 46 rows (36 new), 23 / 36; E4 36 new, 10 / 49.
- **Tests:** unit and API suites on LXC 800 with `VOX_TEST_PROJECT=photonvox-test-n411` and the critical-module check; the engine tests for the
  script (`engine/tests/test_n411.py`).
- **Docs:** ENGINE.md section rewritten (table from the new run), DEPLOY.md (step 11-13, E1, E2, E3, undo, E4, the 411 caveat, new block E5,
  open item), ARCHITECTURE decision 34 amended (and 33, the call classes line).
- **Not done:** a switch for 611 alone (a small change if wanted); an app page for the switches; seven-digit dialing.

## 2026-12-13 — Hickory fully managed, stage 1: add and remove a user and phone on the taken-over phone system (branch `hickory/full-management`, from main at 28cf04e; not merged, nothing run on live-a)

Connor: "Let's do option 3 so I can demo an add user/phone flow", with the demo phone "enrolled and then removed". Built in `photonvox-wt/hfm`. Production
(CT 600, the production Vox app, PhotonID, DNS), CT 610 and the real GDMS were not touched (reads of the real GDMS only to learn shapes: `~/keys/gdms-tools`; the
GDMS account's `sip/account/delete` and `task/add` shapes were read from Grandstream's reference); LXC 800 got only `vox-scratch-hfm`, its SIPp phones, its test database
and image (removed at the end). Design: ARCHITECTURE decision 35; GDMS.md §4b; ENGINE.md "Hickory fully managed"; DEPLOY.md "Hickory fully managed, stage 1".

- **What the old refusal ("adopted", every phone) protected, read from the code** (`rules.py`, `enroll.py`, `adopt.py`, the writer, the takeover): the account step needs the
  extension's SIP password and PhotonVox holds none for a hand-built one; nothing may be pushed to an adopted phone; a removal must not take what was there. Each is now
  its own rule (ENGINE.md has the table).
- **New user:** the publish already created the extension on an adopted domain (the builder emits only the new user's rows as built; the adoption's rows are
  untouched): proved first with the existing code in a test. **Existing user:** the GDMS account that is there is reused as it is (no edit, no delete, no duplicate);
  only a missing account is created, with the engine's password read through the new `photonvox_extension_password` function (SECURITY DEFINER, one extension at a time,
  managed domains only, EXECUTE for `photonvox_rw` alone; `engine/live/gate-ext-password.{sql,sh}`, proved with eight checks on the scratch engine) and kept nowhere.
- **Removal, complete and retryable:** the device in GDMS; for a user the phone's enrollment added: a version without them (the writer removes the extension and the
  voicemail box, so the number is free and the password dies with it), the GDMS account PhotonVox made (`sip/account/delete`, new in the client and the fake), the stored
  password and PIN. Refused for an adopted phone, a hand-built extension, a user another phone uses or the document names, a box with messages. Each step recorded, each safe to run
  again; a failure shows "Removal stopped" and Remove again finishes. `manage gdms remove-phone <org> <MAC> [--with-user] [--dry-run]` is the operator's way. A second phone on an
  extension is told apart from the desk phone by GDMS's own line status.
- **911:** the add screen names the site's validated address, warns that the phone must be there, and asks for a confirmation the API enforces (`location_confirmed`, 422
  `confirm_location`; kept on the phone and in the audit log). **No per-user restricted calling exists in the document or the compiler, so none was offered or invented**
  (every extension has the organization's call classes; only doors differ). A phone at a site with adopted phones joins their GDMS site.
- **Code:** migration 0018 (four columns with defaults: `phone.created_user`, `phone.location_confirmed`, `gdms_sip_account.origin`, `enrollment.with_user`), `phones/rules.py`
  (the adopted refusal gone, `removal_refusal`), `phones/enroll.py` (the account cases, the site join, the removal steps, the status of a shared extension),
  `phones/operator.py`, `engine/passwords.py`, `routes/phones.py`, the web's add page and cards, `fake_gdms.py` (`sip/account/delete`, `task/add`, push modes for stage 2).
  `enroll.py` and `passwords.py` join the 100% branch-coverage list.
- **Proof (`engine/scratch/hfm.py`, `api/tests/api/test_scratch_hfm.py`; 14 of 14 held):** on a scratch engine holding the 2026-11-13 copy of HUEPC's domain with today's history
  replayed and the engine's roles as live-a has them: enroll a new user and phone (one extension row and one voicemail row, nothing else among 120 tables; registers over SIP with the
  generated password and not a wrong one; internal calls both ways; 911 and 9911 take `photonvox.emergency` with the extension's emergency caller ID; nothing dialed), remove it
  (**every table as before: 0 rows differ**), a second phone for the pastor (no engine table changed) and its removal, the number 109 reused, a removal stopped half way and finished.
  Drift 0 after every step; six probe calls go where they went at the start. Details and the table: ENGINE.md.
- **Tests:** `tests/api/test_phones_taken_over.py` (18), `test_enroll_steps.py` (21 with its parameters), `tests/unit/test_phone_rules.py`, `test_gdms_client.py`, `phones.test.tsx` (18); the full API suite
  with the critical-module check passed (every listed module at 100%); the web suite (619) passed. Screenshots at the three sizes: the warning and confirmation, a new user's card with
  both Remove buttons, the Phones list with Hickory's adopted phones (`web/scripts/fixtures/phones-add.mjs`).
- **Not done / not provable offline:** that the real GDMS accepts one account on two devices' lines and deletes an account by id as the reference says; restricted calling (needs a
  per-user class in the document); rotating the password when only a phone is removed (decision 13, still deferred); stage 2 (next commit).

### 2026-12-13 — Hickory fully managed, stage 2: a hand-built extension's SIP password taken over, one at a time (same branch; not merged, nothing run on live-a or in the real GDMS)

Connor's "option 3": Hickory's ten extensions made PhotonVox's own, by a controlled rotation per extension. **An operator command, never automatic**: `manage gdms manage-phones <org> --extension N
--dry-run | --apply | --undo | --finalize [--wait S] [--reboot] [--elevator]` (`phones/convert.py`, migration 0019 `password_rotation`, `engine/passwords.py` `change` and `cache_entry`, GDMS client
`sip_account_edit` keeping the account's names and `reboot`). One extension per run; thirteen checks first (taken over, a user, hand-built, **not a safety phone: the Elevator's HT801 or a user named for what
it is, unless `--elevator`**, exactly one adopted phone and it is online in GDMS, GDMS has its account, the engine's password readable, vox-agent answers, **no call in progress**, the phone registered now, no
publish queued, no other rotation under way); **the engine first, then GDMS** (compare-and-set on the password, cache entry cleared; a registered phone keeps working), verified within 180 s by GDMS (online,
synchronized, line 1 Up) **and a fresh registration on the engine** (the time left rose more than the clock explains: an old registration only counts down); not back in time or any later failure: **the old password
is put back by itself, GDMS first then the engine**, exit 1; both passwords are sealed before the first write; a run that stopped part way is continued by `--apply` again or put back by `--undo`; done: the new
password becomes the extension's `engine_secret`, GDMS's account PhotonVox's (`origin created`), the phone no longer adopted (so remove, reassign and replace work); `--finalize` forgets the old password.
- **Why this order, and what is unproven:** ENGINE.md has the table and the reasoning (GDMS's reference documents neither when an edit reaches a phone nor what the phone does; the order is safe either way,
  and the command verifies instead of assuming). Also not provable offline: that `sip/account/edit` leaves the account's other settings as they were; whether `isSynchronized` moves around an edit. The first
  real extension is the first real answer; `--dry-run` and a quiet hour first.
- **Drift stays clean** (the column is withheld from the read-only login and no hash covers a secret): all five lists empty after every step of the proof and of the unit test.
- **Proof (the same scratch engine, extension 102, SIPp phone following GDMS; 22 of 22 held, the 14 of stage 1 and 8 more):** dry run changed nothing; rotation: back in 15 s, **1 row of 120 tables differs (the
  password column)**, new registers and old refused; undo: the old password exactly back, 0 rows differ; a phone that does not come back: restored by itself, exit 1, exactly, never lost its registration, and
  **a call placed while the engine held the new password and the phone the old one was answered**; a call in progress refuses, the Elevator refuses; converted for good: then Remove (now allowed) and Add reuse the
  account with no GDMS edit. The proof's own harness lesson: FreeSWITCH keeps one registration per user, so its sign-in checks from a spare address replaced the phone's own (the phone is put back after them).
- **Tests:** `tests/api/test_convert.py` (the checks one by one, the rotation in both of GDMS's push modes, a phone that never comes back, a reboot, GDMS gone at each point, a killed run continued, the engine
  refusing, undo, finalize, the operator's command and its exit codes, the drift check), `test_passwords.py`; 100% branch coverage of `convert.py` and `passwords.py` (both on the critical list);
  `engine/tests/test_hfm.py` for the script's own logic (30).
- **Production steps for Connor:** docs/DEPLOY.md, "Hickory fully managed, stage 1" (H1-H5: the deploy, the one engine function, the demo and its removal) and "stage 2" (S1-S4, per extension).
- **Not done:** rotating the password when only a phone is removed (decision 13); restricted calling per phone; anything on the real GDMS.

### 2026-12-13 — Hickory fully managed, the review's fixes (same branch, before the merge; nothing run on live-a or in the real GDMS)

Twenty-four confirmed findings of the review (one high, ten medium, thirteen low; two pairs are the same finding found twice) were worked through; production (CT 600, the production Vox app, PhotonID, DNS), CT 610 and the real GDMS were not touched
(LXC 800 got `vox-scratch-hfm`, its SIPp phones, its test database and image, and the test project `photonvox-test-hfmfix`; all removed at the end). **Fixed:**

- **High: the put back could leave GDMS on the old password and the engine on the new one, with a traceback.** `convert._put_back` now **reads the engine first** and writes nothing unless it holds one of the
  rotation's two passwords; then GDMS, then the engine; every failing step returns a report that says which side holds what and what to run next (`applying`), and `apply` and `undo` never let one escape.
  Both of the review's probes are tests (the restore's engine write failing; someone editing the extension meanwhile), and the second is also proved on the real engine (`b5`: the put back wrote nothing, GDMS was
  not told the old password, `--undo` finished it after the person put the engine right, every table as before).
- **Outbound calls (two findings): proved, then stated and guarded.** On the scratch engine, with the engine holding the new password and the phone the old: a call **from** the extension is refused (403), internal and
  911 alike, the same call with the engine's password is answered (200); inbound still rings. The docs no longer say the phone "keeps working" without that; every rotation that starts now needs
  `--other-line-ready` (someone on site with another line to call 911 with), refused before anything changes without it; DEPLOY says never to run it when 911 from that phone could matter, and to use `tmux`.
  Not changed: the engine-first order (GDMS-first would move the failure to inbound calls; ENGINE.md has the comparison).
- **The restore was never verified.** After a put back (apply and undo) the phone is looked at again (online, line Up, a registration) and the report says what was seen: `phone_registered` is only true then, a registration
  that was already there is called that, and `undo` of a stopped run no longer says "back" without looking; `phone_registered: false` makes `--undo` exit 1.
- **Stopped runs and the bound.** SIGHUP, SIGTERM and Ctrl-C during `--apply` are caught: the old password is put back before the process ends (later signals are only noted, so nothing cuts the put back short);
  a look at GDMS while waiting has no retries and an 8 s timeout, so the bound overruns by at most one look. A hard kill is still continued by `--apply` or put back by `--undo`.
- **Sealed passwords** are cleared from a restored rotation (and from one that never wrote): the live, hand-built password is held nowhere again.
- **`passwords.change`** locks the row (`for update`) before the compare, so it is a real compare-and-set; a test holds a competing edit open and sees it waited for and not written over.
- **Removal:** plain Remove after a stopped "Remove phone and user" finishes the user too (route and operator command carry `with_user` over, no build right needed since nothing is published any more);
  a box with messages is refused **at the request and before the phone is deleted in GDMS** (a message arriving between is caught by the step before anything irreversible); the user of a failed add is taken
  out of the builder's draft by their removal; the removal's publish and audit records name **who asked** (new `requested_by`, `requested_by_label` on `enrollment`, in migration 0018 since nothing has run it);
  a phone removed alone says in the confirmation that it keeps the extension's password (unplug and reset it), and DEPLOY H5 prefers the new user for the demo.
- **Add:** the 911 confirmation is bound to the site, phone, user and address on the screen when it was ticked (a test switches sites after ticking), the old site's address is never shown while a new one loads;
  a user with a number of their own is shown, and recorded with, that number's address (unknown: not offered); no second phone on a safety user (the Elevator) or a user being removed.
- **Hygiene:** the gate script compares the grantee list for equality and no check selects a value that could be a password (proved: a role `photonvox_rwx` with EXECUTE makes `verify` fail, naming it);
  the hash recorded of an account's password is an HMAC under a key derived from `SECRETS_KEY` (the first version's plain SHA-256 is still recognized); the dashboard test no longer fails in the first minutes after
  local midnight and `scripts/remote-test.sh` runs the critical-module check even when a test failed; docs: H2 expects `0019 (head)`, the drift lists name `outside_changed` and the proof now takes the
  `watch-outside` baseline first, the cache-file note, the test count.
- **Not done, on purpose:** rotating the password after a phone-only removal (stage 2's mechanism could, for an extension PhotonVox holds; stated in the words and the runbook instead); the build-right re-check of the person
  who asked for a removal when its step runs (the requester is recorded; the re-check needs the RBAC read in the system session).
- **Proof, again** (`engine/scratch/hfm.py`, from the 2026-11-13 dump, with `watch-outside`'s baseline taken first; **24 of 24 held**: the 22 and two new: the calls out from the extension in the window, refused 403 for an internal call and for 911 and
  answered 200 with the engine's password; and the edit-meanwhile put back). Run once after the fixes were written and once more on the final code. The scratch engine, its network, containers, image and the
  customer's dump copy on LXC 800 are removed (`hfm.py down`), and the result files with them.
- **Tests, on the branch** (`VOX_TEST_PROJECT=photonvox-test-hfmfix`, with coverage): the whole API suite **2698 passed, 10 skipped**, every critical module at 100% line and branch (`rules.py`, `enroll.py`, `passwords.py`,
  `convert.py`, `routes/phones.py` among them); the web suite 623 passed and `npm run build` clean; `engine/tests/test_hfm.py` 36 and the runbook, N411 and prefix-911 tests 40 passed; `scripts/tests/test_lxc800_guards.sh` 60 cases.

## 2026-12-13 - The Users page: add, edit and remove one user (branch `ui/users-flow`, from main at d3d50e4; not merged, not deployed)

Connor, on Hickory Church's organization: "it doesn't seem there's an easy add user flow", for a demo next week. Built in `photonvox-wt/uflow`. Production (CT 600, the production
Vox app, PhotonID, DNS, GDMS, CT 610) was not touched; LXC 800 got only the test project `photonvox-test-uflow` (taken down after each run). Design: ENGINE.md "The Users page".

- **API:** the summary says what waits (`unpublished`: changed, users, added, removed); `GET /phone-system/users/{key}/removal` and `DELETE /phone-system/users/{key}`; the rule is
  `phones/rules.py` `user_removal_refusal` and `where_used` (critical, 100%). Tests: `tests/api/test_users_flow.py`, `test_users_flow_taken.py` (Hickory's shape: its original extensions
  refuse, a new one goes), `tests/unit/test_phone_rules.py`, and the route registries (`test_site_scope.py`, `test_tenants.py`).
- **Web:** Add user (validation in words, next free extension, then publish now with progress, then Add a phone for them), Edit, Remove (checked before offered), a "Not yet on the phones"
  mark per user, a banner and a header Publish; `components/publish.tsx` holds the publish the Overview and the page share; the dialog now keeps Tab inside it and gives focus back to the
  button that opened it; Add phones takes `?site=&user=`; the Email column moved under the name to make room for the row actions. Vitest: 674 (was 624).
- **Screenshots** (`node scripts/screenshots.mjs users-flow`, fixtures `web/scripts/fixtures/users-flow.mjs`) at 1440x900, 820x1180 and 390x844 in `web/screenshots/` (git-ignored).
- **Decisions for Connor:** a user who is still in a ring group (the dialog adds new users to `everyone`, as the import does) cannot be removed until Call flows takes them out, as the
  brief says; an extension cannot be changed in Edit; "Add a phone" waits for the publish because Add phones lists published users only.

### Users page review fixes (same branch, 2026-12-13)

The review of the branch (confirmed findings: 3 medium for correctness, 4 medium and 5 low for accessibility, 3 for tests, the rest low) is fixed:

- **A user removed from the draft is not published out from under a phone or messages.** Remove only edits the draft, so the publish asks again (`service.dropped_refusal`, in the request that queues it and in the worker before it writes):
  a version that drops a user the live one has is refused (409 / failed with the sentence) while a phone that is not being removed is on them, or their voicemail box holds messages. Adding a phone
  for a user taken off the page and not yet published is refused (`user_removal_pending`, `rules.Choice.removal_pending`). The voicemail sentence no longer says "adapter".
- **The page says what else a publish sends**: `unpublished.other` names the parts besides users that differ (menus, numbers, hours, ring groups...; a new user's place in a ring group is their own
  change), shown in the Added dialog and the banner.
- **A page that is out of date cannot put its copy over a newer one**: `PUT /phone-system/draft` takes the optional `based_on` (the `draft_updated_at` the page loaded) and answers 409 `draft_changed`.
- **Remove for a user never published** takes them out of their ring groups with them; a person who may not change ring groups is told before the button (`not_allowed_change`).
- **Add** offers a person limited to some sites only their sites and no ring group; Edit and Remove are not offered for other sites ("Not at your sites"). The group hint follows the group's way of ringing.
  Switching a voicemail box off is refused while a menu, number, ring group or door station still sends callers to it.
- **Keyboard**: the dialog's Tab trap listens on the page (focus that fell to the page comes back in); busy buttons use `aria-disabled`, so they keep the focus.
- **Layout**: the Users table turns into cards below 1300px (Edit and Remove were clipped at 1000-1300px), Edit above Remove in the table; 44px controls in cards and dialogs on a phone; a dialog's buttons stack on a phone;
  the info badge text is 4.5:1 or better in both themes (an override in `app.css`; the fix belongs in photon-ui). The screenshot script also shoots 1280 and 1024 (`SHOT_SIZES`, `SHOT_WIDTHS`) and reports a table wider than its room.
- Wording: no "draft" in the page; save errors name the field ("Direct number: ..."); the removal confirmation is a banner. Not changed: the default ring group `everyone` for someone who may change groups (as the import).
- Tests: API (`VOX_TEST_PROJECT=photonvox-test-uflowfix`) and web, see the landing entry below.

### Landed on main (2026-12-13)

Merged `ui/users-flow` into main at d3d50e4 (`photonvox-wt/uflowland`). Nothing deployed. Tests: the whole API suite **2746 passed, 10 skipped** (`VOX_TEST_PROJECT=photonvox-test-uflowland`, with coverage), every critical module at 100%;
the web suite 688 passed, `tsc -b` and `npm run build` clean. Two existing tests set up a published user who was not in the draft (now the Remove state, which the Phones page refuses); they put the user in the draft too.

## 2026-12-14 - A user's change puts itself on the phones (branch `ui/users-autopublish`, from main at 9f7de83; not merged, not deployed)

Connor: "it would be nice if adding a user and phone didn't have this seemingly extra step of actually publishing. Is there some way to make that seamless?" then "Please do". Built in
`photonvox-wt/uauto`. Production (CT 600, the production Vox app, PhotonID, DNS, GDMS, CT 610) was not touched; LXC 800 got only the test project `photonvox-test-uauto`. Design: ENGINE.md
"The Users page", "Putting a user's change on the phones itself".

- **Web:** Add user, Edit and Remove save and publish in the one dialog with progress and a plain result (`components/userChange.tsx`; the state lives on the page so a closed dialog does not abandon
  it). "Also set up a phone for them" (off) goes on to Add phones with the site and user chosen. Other waiting changes (users by name, menus, numbers...) are asked about before anything is sent:
  Publish everything, Save only, or Back. A failure says the phones are as they were. The header Publish, the banner and the Overview stay for everything else. `useDraft` gains `save`
  (the summary or the sentence), `usePublish.publish` takes `{basedOn, quiet}` and answers, and the dialog's Tab trap now wraps from a message the focus was moved to.
- **API:** one change, `POST /phone-system/publish` takes an optional `{based_on}` and refuses 409 `draft_changed` when the draft moved (closes the window between the page's save and its publish);
  nothing else, no setting. Tests: `tests/api/test_users_flow.py` (the refusal, the fresh stamp going through, no stamp as before, role and organization checks).
- **Screenshots** (`node scripts/screenshots.mjs uauto`, fixtures `web/scripts/fixtures/users-autopublish.mjs`, `SHOT_SIZES=desktop,tablet,phone`) in `web/screenshots/` (git-ignored).
- **Decisions for Connor:** Edit and Remove ask nothing extra (Save and the Remove button are the one confirm); a failed publish keeps the change in the list rather than undoing it (Publish again is offered);
  where calls ring on the table stays save-then-publish.

### 2026-12-14 - the review's fixes to `ui/users-autopublish`

Confirmed findings (1 high, 6 medium, 8 low) fixed on the branch (`photonvox-wt/uauto`): the page now asks before publishing over hand changes on the engine (Publish anyway / Save only / Back); a refused `draft_changed` reads the page again
(`useLoad.read` answers what it read) so Publish now asks about what is there; a version the list does not show is looked for again, never locks the page and times out into "sent, cannot see how it went"; "the phones are as they were" is said only when the
error says so (an interrupted publish is "may hold part of it"); problems found on the page as it was no longer hold a change that fixes them; the banner offers "Add a phone for X" instead of promising "Opening Add phones…"; the second question has no Back; the
app column is read again after a publish; focus goes to the page's news or heading when the opener is off or gone; the banner's buttons have layout and 44px on a phone; plain reasons ("test calls did not ring where they should"); a spinner, "Close, keep going"
and an offline note while it works; `draft_updated_at` moves on the operator paths too (readopt, protect-apply, ring reset, undo, demo seed). The screenshot script lost its stale `users-flow-add-publishing/published/add-done` rows; a Shift+Tab test that could not fail now can.

## 2026-12-16 - New SIP accounts carry the voicemail code (branch `gdms/new-account-voicemail`, from main at 18f8365; not merged, not deployed)

Connor: "Please proceed with steps 1 and 2" (step 1: new accounts get `*97` by themselves). Built in `photonvox-wt/vm`. Production, CT 600/610 and every real GDMS write were not touched; the real GDMS was only read
(`sip/account/list` and `sip/account/info`, both versions); LXC 800 got only the test project `photonvox-test-vm`.

- **Why:** the phone's "configure voicemail" prompt (Hickory's Main Office, 2026-12-14) comes from the account's `voiceMailAccessNumber`, which enrollment never sent. Every account PhotonVox creates now carries `*97`
  (`VOICEMAIL_ACCESS_NUMBER` in `app/gdms/client.py`; the engine's own-box voicemail code, `*98` is the main menu). A constant, not a setting: the instance has no per-engine voicemail code to use.
- **Which call:** the reference (`api_data.js`, parsed as data) documents `voiceMailAccessNumber` (optional string, top level) on `sip/account/add/single` v1.0.0, the call enrollment already uses, as well as on `add` and `edit`
  v1.1.0. So the one add carries it; no follow-up edit. Reused accounts (adopted, or one GDMS already had) are not edited. The same field is not documented on the v1.0.0 `edit` PhotonVox uses for password changes.
- **Not knowable:** GDMS does not return the field (`sip/account/info` and `list` have no such key, checked on the real API), so PhotonVox cannot confirm it later; and it is not proven that PhotonVox's own v1.0.0 edit of a
  created account keeps it. The first real password change on a created account will show it (docs/GDMS.md, "The voicemail code on a new account").
- **Tests:** the fake GDMS stores the field on add and edit; the contract sample for the add carries it; new unit tests (client default and override, contract body) and, on the taken-over phone system, a new user's account
  holds `*97`, a reused account is not edited (its hand-built accounts are made with none and stay so), and an existing user's missing account is created with `*97`. Whole API suite 2750 passed, 10 skipped
  (`VOX_TEST_PROJECT=photonvox-test-vm`, with coverage); critical modules at 100%, `app/gdms/client.py` fully covered.

## 2026-12-17 - The real GRP2602G label: serials do not end with the MAC (branch `scan/real-label`, from main at 8be9b8e; not merged, not deployed)

Connor sent a photo of a real GRP2602G box label. Read by eye: "GRANDSTREAM", "GRP2602G" (text only), "S/N 34C04Y06FC" over a Code 128-looking barcode, "MAC EC74D76CE70E" over a Code 128-looking barcode, "P/N 962-00146-12A" (text
only) and an EAN-13 retail barcode, 6947273704133. Built in `photonvox-wt/lbl`. Production, CT 600/610 and every GDMS write were not touched; GDMS was only read (`device/list`, org 196883).

- **The finding:** the rules assumed a serial ends with the MAC's last six digits (from GDMS's 16-character reference examples). Real serials are 10 characters and do not: this label (34C04Y06FC / EC74D76CE70E) and all seven devices in Hickory's
  GDMS account (e.g. 34C04YF9B4 / EC74D76CE584, 34702F8407 / EC74D74005BC on the HT801V2, 357089F977 / EC74D7B10B4A on the GRP2650). Every real phone would have shown "The serial number does not end with the MAC's last six characters".
- **Fixed:** that warning is deleted, in the scanner (`web/src/phones/label.ts`), on the server (`rules.serial_matches_mac` removed; `routes/phones.py` warns only about a non-Grandstream MAC) and in the docs (GDMS.md section 7, ARCHITECTURE §13).
  The serial tie-break is gone: a labelled ("S/N") serial wins, else the first one read. Pure-digit strings are never serials (the EAN-13 is ignored), a bare 12-digit decimal is a UPC-A and not a MAC, and a labelled serial needs a letter.
  A serial stays 8-24 letters and digits; Grandstream's MAC prefixes (EC74D7 included) are still checked and still only warn.
- **The fake GDMS** (`tests/fake_gdms.py`) refused a serial that did not end with the MAC's tail and was not 16 characters (error 30010). It now takes any 8-24 letters and digits and refuses another serial only for a MAC whose real serial a test sets (`serials`).
- **Tests:** web `label.test.ts` (the label's three barcodes in all 6 orders, repeated, prefixed, with the EAN, and four more real pairs; pasted lines in both orders; the EAN and a UPC-A ignored); API rules and route tests (a real pair is added
  with no warning; the old warning is gone; `rules.py` stays at 100% branch).
- **Headless camera** (`web/scripts/scanner-camera.mjs`): two new labels drawn like the box label (S/N and MAC Code 128 with their text, P/N as print, the EAN-13), one with all three barcodes and one with only the two Code 128, at 1440x900, 820x1180
  and 390x844. The page reads MAC EC:74:D7:6C:E7:0E and serial 34C04Y06FC from each, with no warnings, and adds the phone. A probe in the same run runs the page's own ZXing pipeline over the video and shows it decodes the EAN-13 too and
  the label rules still ignore it. The script also had gone stale (the 911 confirmation tick); fixed.
- **Not proven:** that a real phone camera decodes the real label's barcodes (the headless run draws them with bwip-js; the label's symbology and bare values are read from a photo by eye); what GDMS's 30010 actually compares.
- **Review fixes (same branch):** (1) a barcode text with "MAC SERIAL" separated by a space is two fields, not one 22-character serial (an unlabelled serial never holds a space); (2) the server's `normalize_serial` now refuses a serial of digits only (the EAN-13), both sides use the
  same explicit white-space set (the BOM, U+0085 and U+001C-U+001F differed), and one table of cases (`api/tests/fixtures/phone_label_rules.json`) is read by both the vitest and pytest suites; the server still checks shape only (a UPC-A is the camera reader's call), and the comments say so;
  (3) a label word needs a separator after it, so a bare serial such as `SN1A2B3C4D5E` or `SERIAL12345` is kept whole; (4) a typed or pasted 12-digit MAC (another vendor, a test unit) is kept with the non-Grandstream warning, and only a camera read drops it as a UPC-A;
  (5) a test pins that a serial ending with the MAC's tail gets no preference; (6) `scanner-camera.mjs` writes its 27 MB videos to a folder of its own and removes it on exit (nothing is left in /tmp); (7) the header of `label.ts` states the labelled/unlabelled serial rule correctly.

## 2026-12-17 - Removing a phone resets it and kills its password (branch `phones/reset-on-remove`, from main at 8b6531b; not merged, not deployed)

Connor, after the live rehearsal of add user + phone by barcode: a removed phone should be factory reset, and, "if we can't confirm that a phone has actually been reset, we should rotate the sip password. Maybe we should do that regardless... we can then just remove it from the list, no matter what." Built in `photonvox-wt/rst`. Production, CT 600/610, DNS and every GDMS write were not touched; GDMS was read once (`task/list`, org 196883) to learn the real shape.

- **The rule:** the guarantee is that the password the phone holds stops working; the factory reset is best effort; the removal never waits on either and always completes (only GDMS or the engine being unreachable stops it: "Removal stopped", Remove again). No tick box and no "Remove anyway": the dialog says "The phone will be factory reset, and its password will stop working, so it can't be used with this extension again", and the page then says what happened, per item (reset / reset requested, phone offline / not reset; password dead / shared extension).
- **Steps** (`api/app/phones/enroll.py`, new critical module `app/phones/retire.py`, pure decisions in `rules.py`): `reset_requested` (task/add type 2, immediate, BEFORE the device is deleted), `reset_checked` (45 s at most, every 3 s, task/list status 3 = finished; an offline phone is looked at once; going offline alone is only "requested"), `device_deleted`, then `credential_done`. A Remove again is a new enrollment: `retire.inherit` takes over the earlier one's reset so it is never asked twice and its result is kept. The outcome is `enrollment.result` (migration 0020, with `password_rotation.purpose`), shown in the card (`enrollment.result`, `removal` before) and in `manage gdms remove-phone`'s answer.
- **The password:** user created by the enrollment: the existing user removal kills it with the extension. Extension stays and no other live phone (a phone being removed does not count) uses it: a new 24-character password, device deleted first (so GDMS cannot push it to the leaving phone), engine compare-and-set + cache clear (`convert._engine_to`), `engine_secret` = new, GDMS account edited, one `password_rotation` row (purpose `removal`, sealed before the first write; a rotation that began is always finished, a phone added meanwhile heals GDMS through the normal changed-password edit). Shared extension, an extension that was there before PhotonVox, an account GDMS had before, no extension: nothing is changed and the result says so ("This extension is shared with N other phones, so its password was not changed. The removed phone may still hold the password. Reset it by hand."). **Known limit:** no "also change the password" button for a shared extension, because it cannot be made safe (docs/GDMS.md section 9).
- **Never touched (server side, tested):** an adopted phone (Hickory's six desk phones, the HT801: refused 409 at the request, failed by the worker, refused again inside `retire.ask`/`credential`), a phone PhotonVox did not enroll (no "add" enrollment: a converted phone), a safety line. Removal of the last two goes on without a reset or new password and says so.
- **Operator:** `gdms remove-phone ... [--reset-timeout <5-300 s>] [--no-reset]`; `--no-reset` skips the reset only, is kept on the enrollment, and is not a parameter of the API (a test sends it and sees it ignored).
- **Fake GDMS** models tasks (accepted, running, finished 3, failed/expired 4 are its own), the phone's memory (`held`, `graveyard`, `reset_log`) and the three unknowns as switches `apply_pending_on_connect` (Connor's hypothesis), `delete_cancels_pending`, `reset_latency_s`, plus `fail_reset`. Every combination of the first two is tested: the password is dead in all four, the reset happens only when both GDMS keeps and applies the task.
- **Learned from the real API (read only):** task/list rows are `{id, taskType, status, startTime, endTime, orgId, name, creator}` (the reference describes the call wrongly); the one task (a reboot) had status 3 and an end time five minutes after its start, which suggests an instant task is not kept forever. New samples in `contract/gdms/samples/task-*.json`.
- **Unproven, first to test at the next rehearsal** (procedure in docs/GDMS.md section 9): does an offline phone get the reset when it connects, and within what time; does deleting the device cancel the pending task; how long an online phone takes and when status 3 appears; the other task statuses; whether task/add's answer carries `taskId`.
- **Tests:** `tests/api/test_retire.py` (36 test functions, more with parametrization: online, the four offline combinations, failed task, no task id, restarting, failed look, device gone, refused task, unreachable GDMS and one task asked once, shared and its last phone, both leaving, no extension, account not ours, lost record, no account, stopped and continued rotation with another phone added, unreadable engine, engine cache failure, password changed by someone else, web cannot skip, operator options), `tests/api/test_retire_taken.py` (adopted x3, steps' own guard, original extension, converted phone, safety line, with-user online, Remove again, `inherit`), rules, client, contract and fake unit tests, the migration test, and the existing removal tests updated for the new steps. Web: sentences per case, the watched removal and its result banner, a stopped one. Screenshots `phones-remove-reset`, `phones-remove-offline`, `phones-remove-stopped` at 1440x900, 820x1180, 390x844 (the dialog's words are written beside each as `.dialog.txt`).

**Review fixes (same day, same branch).** (1) One run at a time: `run_one` claims the enrollment with a lease before any step (a removal now waits up to 45 s, so the worker's tick used to start a second run: lost update on the steps, a second rotation, `_fail` bringing a removed phone back); `_fail` never moves a removed phone; DELETE and retry lock the phone's row. (2) Only a device PhotonVox made is reset: `_add` records `device_asked` and `preexisting` (GDMS already had the MAC) on the enrollment's result before the device step, and `retire.enrolled` needs an add that reached `device` without `preexisting`; a failed add that never made a device is not reset. (3) and (4) The sentences where the password stays (shared, original, account not ours) no longer say GDMS will wipe the phone; they say to reset it by hand, whatever the reset came to. (5) 44 px buttons on the Add page's cards and on the result banner. (6) `GET /phones/removed` and a result list on the Phones page that survives leaving the page, is followed while a removal runs, and is dismissed per browser; the dialog says it can take up to a minute. (7) Focus: the result region is always on the page (live region), focus goes to the result when the pressed button leaves, and to the heading on Dismiss. (8) The reset wait's clamp is pinned by a test. (9) The test count above is corrected.

## 2026-12-17 - Call handling phase 0: golden rows, stable shared-mailbox numbers, the call-behavior harness (branch `callrules/w0`, from main at 8b6531b; not merged, not deployed)

Connor's answers to the ten decisions in `docs/CALL-HANDLING-PLAN.md` are recorded at the end of that file; this is the plan's phase 0 and nothing else. Production, CT 600/610, PhotonID, DNS and GDMS were not touched; LXC 800 was used for
the test runs and a scratch engine (`vox-scratch-crb`, closed network, removed after). Details: docs/ENGINE.md, "Call handling, phase 0".

- **Golden plans and rows** (`api/tests/golden_cases.py`, `tests/golden/`, `tests/unit/test_golden.py`): four documents (the two samples, `everything`, a Hickory-shaped one) frozen as today's compiler plan and builder rows, manifest, meanings
  and cache entries. Frozen first, in their own commit, from the code before the next change (the same tests passing on the baseline tree on LXC 800); the box-number commit's golden diff is the number alone and each box object's meaning hash.
- **Zero rows**: the Hickory-shaped adopted publish with no new setting writes nothing, asserted on the build, its manifest, and the writer against a FusionPBX-shaped database (not one insert, update or removal, no date moved, no cache entry), plus the contrast that a changed object writes exactly its rows. Hickory's real ring times and forwards were read from the operator's report (not committed): every ring time is 30 except the Elevator's 120, no forward or Do Not Disturb anywhere.
- **`Box.number`**: stored, read on documents that lack it as 9901 and up by key (what the engine holds), highest plus one for a new box; a page that sends none cannot renumber (the server keeps the running version's numbers); duplicates cannot be published; the web keeps a box's number when it edits it.
  Document shape change: `contract/phone-system/schema.json`, the sample, `web/src/api/types.ts`. No row of any existing document changes.
- **The harness** (`engine/scratch/callbehavior.py`, five SIPp scenarios, `api/tests/api/test_scratch_callbehavior.py`, `engine/tests/test_callbehavior.py`): 15 cases of what a call does when nobody picks up, with a baseline of today's behavior recorded and checked by a second run.

## 2026-12-17 - Removing a phone no longer puts the new password into GDMS; it deletes the user's account there (branch `phones/removal-account-delete`, from main at 712c99a; not merged, not deployed)

Connor's decision, after reading what the removal did: (1) there is no reason to put the new SIP password into GDMS until a new phone is registered to that user; (2) the user must be dissociated from the account in GDMS so the removed phone cannot end up re-registered. Built in `photonvox-wt/removal-account-delete`. Production, CT 600/610 and every real GDMS write were not touched.

- **What changed** (`app/phones/retire.py`, critical; `enroll._remove`): `_rotate` now changes the password in the engine only (the sealed `password_rotation` row is `forgotten` as soon as the engine and `engine_secret` agree; no `sip/account/edit`). A new step `gdms_account_removed` (`retire.account`) follows `credential_done`: for a removal whose credential result is `rotated`, the SIP account PhotonVox created (`origin` `created`) is deleted with `sip/account/delete` and the record with it. `sip/account/delete` is the only GDMS call known for it: `device/account/configuration` has no known "unassign" form and none was guessed. The next phone enrolled to the user finds no account and creates one with the extension's then-current password (`enroll._account`, unchanged), which is also what heals an account whose recorded hash differs (the kept case).
- **Rules that stay**: never blocks the removal. Transient GDMS errors (the call's, or the batch's own 50004/50012/13000/40002 for the account) retry like any step and the engine is not changed again; `50025` and `31000` mean already gone (done); any other refusal leaves the account and the record, records `account: kept` with the code, logs a warning, and the card says the old (dead) password is still in Grandstream's account. Adopted and not-enrolled phones, safety lines, original extensions, `existing`/`account_not_ours` accounts and shared extensions are never rotated and their account is never deleted. A removal with the user keeps its own `account_deleted` step (this step does nothing for `user_removed`), so nothing is deleted twice. No record of an account: nothing is deleted (`none`). Another live phone on the extension by then: the account is kept for it (`in_use`).
- **Words** (`rules.credential_words`, `_account_words`): after "Its password no longer works." the card says "Its Grandstream account was deleted; a new phone for this user gets a new one." (or the `in_use` / `kept` sentence). The same text is in `manage gdms remove-phone`'s answer; its dry run now says the password is changed in the engine only and lists the account deletion (and says `account_not_ours` when GDMS had the account first, which the removal already did). The web dialog says the same before it is asked.
- **Fake GDMS**: `sip/account/delete` empties a device's line (existing), and `account_delete_refusals` makes one account's deletion refused in the batch answer; `fail` already injects call-level codes.
- **Tests** (`tests/api/test_retire.py`): the online removal (no edit, account and record gone, order device then account, steps, audit `account`), the new phone afterwards creates a fresh account with the current password and registers, offline phones under the four combinations, the lost record, the retry after a stopped account step (password changed once), the permanent refusal (call-level and in the batch) and the new phone healing the kept account, a transient batch code retried and then a refusal recorded, 31000 as the call's own answer, a phone added while the removal finishes (`in_use`), shared / original / `account_not_ours` / none never delete, a seeded finished step not run again, the fake's line emptying, the operator's dry run; `test_phone_rules.py` for the sentences; web `phones.test.tsx` for the dialog and the result.
- **Unproven**: everything about real GDMS (see docs/GDMS.md section 9, items 6-7 and rehearsal E): whether it deletes an account a device still holds, and that a new phone's `sip/account/add/single` after the delete gives a registering line. One narrow window is not closed (section 9).

**Review fixes (same day, same branch).** Seven findings, each reproduced first. (1) *Stale record after a kept account* (two findings): when GDMS would not delete the account and Photon then deleted it by hand as the card says, the next add edited an id GDMS no longer had (50025) and failed for good; `enroll._account` now treats 50025/31000 on the edit as "no such account", drops the record and makes a new one (an unreachable GDMS has code None and is not that answer: first draft of the fix took it for gone, caught by its test). (2) *Stale `others`* (high): the check for other phones ran once, before the reset wait; a handset swap (new phone added during the wait) was rotated under the new phone and the account was kept with the old password. `retire.credential` asks again right before the change (`shared` when someone is on it), and `retire.account` brings an in-use account up to the extension's password (a permanent refusal is recorded as `gdms_code`, a transient one retried). (3) *The Remove dialog promised what the removal did not*: the card's plan ignored the account's origin; `rules.with_account` is now the one decision for the removal, the card and the operator's plan, `removal.account` says `delete` only when a record of an account PhotonVox made exists, and the dialog says so (and has a sentence for `account_not_ours`). (4) *`sip_account_delete` read a refusal in words as a delete* (`None`): it now answers `UNREADABLE_REFUSAL` (0), a refusal that is kept. (5) *No record, account still in GDMS*: the account step reads GDMS and says `unrecorded` ("PhotonVox had lost its record ... Ask Photon to delete it") instead of silence; nothing is deleted without a record. (6) *Remove again after a failed account step, with a phone added since* was judged `shared` and said "reset it by hand"; `inherit` now carries a `rotated` credential (and its step) over to the new enrollment. No migration. Tests: `test_retire.py` (the kept-then-deleted-by-hand add, the edit refused for another reason, the refusal in words, card against removal, the handset swap in the wait, the instant before the write in three ways, Remove again, a record no longer ours, the operator's dry run with no record), `test_phone_rules.py`, `test_gdms_client.py`, `phones.test.tsx`.

## 2026-12-17 - Call handling wave 1: the rules, the one resolver, the rows, the writer, the API, the proofs (branch `callrules/w1`, from main at 52f1510; not merged, not deployed)

Phase 1 of `docs/CALL-HANDLING-PLAN.md` with Connor's ten answers, backend only (the screens are the next wave). Production, CT 600/610, PhotonID, DNS and GDMS were not touched; LXC 800 ran the test suite (`VOX_TEST_PROJECT=photonvox-test-cr1`) and a scratch
engine (`vox-scratch-crr`, closed network 172.31.84.0/24, removed after). Details and the proof table: docs/ENGINE.md, "Call handling, wave 1".

- **Model and resolver**: `CallRules {ring_seconds, no_answer, busy, offline}` on the organization, the site (added: cheap, decision 6) and the person; `ToHangup` ("the call ends") only inside rules; `app/document/calls.py` (`effective_calls`) is the one place that
  resolves them (most specific wins, field by field; `busy`/`offline` follow that layer's `no_answer`; an inherited outcome that leads back to the person does not apply to them; a site's `unreachable: none` still hangs up offline phones). Compiler, validator, sentences and
  monitor read it.
- **Rows**: the plan key `calls` only where something differs from FusionPBX (a document with no rules compiles to the plan it always did: golden plans and rows byte-identical, takeover zero-row test unchanged); `call_timeout`, `forward_no_answer_*`,
  `forward_busy_*`, `forward_user_not_registered_*` built from document keys only (`check_forward`: six shapes, never 911/933); an explicit value always writes; the manifest remembers what was written (`engine_object.managed`, migration 0021) so a cleared setting
  puts the adoption day's value back and a value changed by hand meanwhile is left alone; the hang-up dial plan comes to a taken-over domain only when a rule needs it; a rule to a taken-over domain's own menu or group dials its engine extension.
- **Validation**: unknown targets, a new rule to a switched-off box (error) against the same on an existing target (note), a person's own rule leading back to them, loops through rules/groups/menus, a rule ending the call of a 911 call-back user; notes in the summary.
  Who may change what: the organization's default is organization-wide (`policy.ORG_WIDE`), a person's and a site's ride with their site.
- **API/contract/web types**: `GET`/`PUT /phone-system/call-rules` (resolved view, sentences, the engine's own ring time for "Keep 120 seconds", what the next publish changes), `notes` in the summary, `schema.json`, `call-rules.sample.json`, `types.ts`.
- **Monitor**: where a rule sends calls to an offline phone is said in the rule's words (Dashboard, extension page, alert emails' "meanwhile").
- **Proofs** (`engine/scratch/callrules.py`, `tests/api/test_scratch_callrules.py`; `callbehavior.py` took `VOX_CRB_NAME`/`VOX_CRB_OCTET` so the two harnesses never meet): all 12 of the plan's proofs ran with real publishes and calls; all passed except two parts that did not run
  (`limit_max` with `!USER_BUSY`; the `*72` feature code itself, the columns it writes were). Found: a rule to Hickory's own menu was a 480 (its extension is 900) and is fixed; an unplugged but registered phone is not "offline" to FusionPBX (the `offline` forward governs an
  unregistered one; which rule an unplugged one follows is not settled: see the review entry below); FreeSWITCH loops forwards for a minute and then 503; the plan's "set 45 then clear leaves 45" worry was wrong for the columns an adopted row holds.
- **Tests**: unit (`test_call_rules.py`, `test_call_rules_rows.py`, monitor wording), writer against a FusionPBX-shaped database (`test_call_rules_writer.py`), API (`test_call_rules_api.py`); critical modules 100% including `calls.py`, `validate.py`, `fusionpbx.py`, `writer`'s put-back.

## 2026-12-17 - Call handling wave 1, review fixes (branch `callrules/w1`)

Fixes for the review's 14 confirmed findings; no production, GDMS or deploy. LXC 800 ran the suites (`VOX_TEST_PROJECT=photonvox-test-w1fix`, `-w1land`) and a scratch engine (`vox-scratch-cr1f`, 172.31.87.0/24, removed after).

- **High: the stored fingerprints.** The text-boolean reading in `compare.norm` changed 132 of Hickory's 801 stored hashes (dial plan details with `"true"`/`"false"` text), which would have flagged its hand-built and global dial plan rows as edited at the first drift check and refused `import-routes-apply`. `service.extra_hash` now uses the frozen `compare.stored_norm`; `norm` (comparisons only) keeps the reading. A hash computed before the change is held in `tests/unit/test_stored_fingerprint.py`.
- **The Elevator.** A safety line (named for what it is) never inherits the site's or the organization's rules; its own rules count. The scratch proof 10 now shows the Elevator staying 120 under an organization default of 20 while everyone else gets 20. Limit: an analog adapter by model (HT) is not visible to the document; do not save an organization default on a live system before such a line is named for what it is or has its own rules.
- **Writer and takeover.** `readopt` is refused while the draft holds a call rule or the engine holds what one wrote; the manage dry-runs build with the previous record (put-backs show); a put-back no longer overrides a column the same version gives another value (rule cleared and the site's `unreachable` changed together); a hand-edited ring time after a clear is documented (kept once, put back by the next publish) and tested.
- **Document.** `box_number_extension` (a box number may not be a person's, door's or paging group's number); the 911 call-back problem is reported once per place the rule is set; the sentence for a chained person uses the engine's ring time there (`built_ins`); the offline sentence says "disconnected for a while" (unplugged-but-registered is unproven, see ENGINE.md proof 5).
- **Builder.** `check_forward` refuses every service number (911, 933, 988, 811, and after an 8 or a 9) in every mode; the "property-tested" claim is now an exhaustive test over the extension shapes.
- **Tests added.** The site filter of `GET /phone-system/call-rules`; the Dashboard, the extension page and the alert email each with a real rule; readopt refusal; the dry-run's put-backs; sentence boundaries (60/61 seconds, four hops, voicemail off with a rule).
- **Scratch proofs re-run on the fixed code** (`callrules.py run`, all 12 proofs, real publishes and calls): 39 checks ok, 0 failed, 2 not run (as before: `limit_max` with `!USER_BUSY`, the `*72` code itself). Proof 5's unplugged case now uses distinct rules and is recorded in `results.json` (outcome: 408 at 3.9 s, neither rule applied); proof 10 shows the Elevator staying at 120.

## 2026-12-17 - Call handling wave 2: the screens (branch `callrules/w2`, from main at e680711; not merged, not deployed)

Edit user's "When someone calls", Call flows' "When nobody answers" (the organization) and a site's own, all through the existing auto-publish flow; Connor's answers (decisions 1 to 10 in `docs/CALL-HANDLING-PLAN.md`) held. Details and the list of what is not here: `docs/ENGINE.md`, "Call handling, wave 2". Production, CT 600/610, PhotonID, DNS and GDMS were not touched; LXC 800 ran the API suite (`VOX_TEST_PROJECT=photonvox-test-cr2`).

- **Screens**: `CallRulesFields` (the two fields, the live sentence, Why, problems, notes), `LayerRules` (organization and site), the Edit user section, the Call flows card, the Sites column and dialog, the voicemail checkbox's plain words, "Keep 120 seconds", the door note.
- **One path**: a default's change is a `ChangeSpec` with `rules`, through `useUserChange` and `ChangeStatus` (same progress, same question, same failure words). `unpublished.other` names the two parts so a change is not asked about as "another".
- **API**: the preview route, the layer views, `safety` and `inherited`; wave 1's `KeyError` for a rule naming something removed fixed.
- **Decision 6**: the site layer was in wave 1's resolver, so the Sites control is in this wave (small).
- **Deviation**: the sentence stays "Calls ring here for 20 seconds, then go to the Office voicemail." (one wording, from the API, also used by the monitor), not "If Pat doesn't answer in 20 seconds, the call goes to ...".
- **Docs**: `docs/DEPLOY.md` H5 step 7 is the call-handling demo ("set Pat to ring 20 seconds then go to the Office voicemail; call her; do not answer"), with its undo and Hickory's cautions.
- **Not run**: a real call; the screens against the real API in a browser.


## 2026-12-17 - Call handling wave 2: review fixes (branch `callrules/w2`)

The confirmed findings of the wave 2 review, all fixed (details: `docs/ENGINE.md`, "Wave 2 review fixes"). The one high (the organization view and preview listed people and sites the caller may not see) and the 500 on a rule that rings a missing person are fixed with tests; "their voicemail" chosen over a default is now written, proved on a scratch engine (proof 13); a default saved on a phone system taken over in place lists the phones whose hand-set settings it writes over and asks for a tick; Save waits for the preview; the sentence is hidden while the form is incomplete or the answer failed; labels are short enough for a phone; test gaps closed (mutants killed); DEPLOY step 7 and the dates corrected. Not done: the group's own "then" in a group sentence; `routes/phone_system.py` is not in the critical list.

## 2026-12-17 - Hickory as a normal tenant: a converted phone is PhotonVox's own (branch `hickory/normal-tenant`, from main at f8e4a90; not merged, not deployed)

Connor: Hickory's phone list says "Changed only by Photon" on every phone and staff can change nothing; "we need HUEPC to be a completely normal tenant". Why: the seven phones are `adopted` (PhotonVox holds none of the hand-built
extensions' passwords, so it cannot reset, re-key or remove one). The audit's correction: conversion (`manage-phones`) already cleared `adopted`, but the phone stayed "not enrolled" and its extension "original". No production, CT 600/610,
GDMS write or deploy; tests on LXC 800 (`VOX_TEST_PROJECT=photonvox-test-nt`).

- **Marker**: migration 0022, `phone.converted_at` (nullable, no default, no backfill), set only by `convert._record_done`, cleared only by `--undo`.
- **Rules**: `retire.enrolled` counts a converted phone (reset, rotation, GDMS account deleted on Remove); `enroll.original_extension` is now "hand-built and no `engine_secret`" (read as the system; the API's role cannot read the table); a removal closes the
  takeover's rotation first (`convert.forget_old`; the one-live-rotation index would otherwise have failed the removal); `--undo` re-adopts only the phones it marked and that are still live.
- **Safety line**: `rules.kept_safety_line` (adopted or converted and `is_safety`): `locked: "safety"`, web Remove refused (409 `safety_line`), reset and re-key refused as before; conversion with `--elevator` stays the operator's choice.
- **Words**: one sentence each for adopted (`rules.ADOPTED_SENTENCE`) and safety (`SAFETY_LINE_SENTENCE`) in the API, the worker and the Phones page ("Not taken over yet" / "Safety line" badges); the Users remove dialog says a hand-built extension has things PhotonVox cannot see.
- **Also**: template start-again refused on a taken-over phone system (API and button); `gdms adopt` says a converted phone is PhotonVox's own.
- **Kept, with reasons**: the table in docs/ENGINE.md "Stage 2, result". **Not done**: the three phone-less extensions cannot be converted; ring choice/app pairing stay off (need the gateway and D11); 911 carrier registration skipped for adopted domains was not checked against production.
- **Docs**: GDMS.md 4c, ENGINE.md stage 2 result, DEPLOY.md "Converting one Hickory phone". Screenshots `web/screenshots/phones-normal-tenant*` at 1440, 820, 390 (git-ignored).

### Review fixes (same branch, 2026-12-17)

Nine findings, all checked against the code first. Fixed: the operator's `gdms remove-phone` removed a converted Elevator with no flag (now refused as `safety_line` unless `--elevator`; one rule, `retire.safety_line`, for the page and the command); the page's locked sentences now
say who to ask and are the API's own words (a unit test reads `Phones.tsx` and compares), and the safety sentence no longer claims a safety line for a fax adapter ("an analog adapter or carries a safety line"; badge "Photon staff only"); the Add phones picker's label is back to
`ask Photon (a safety line)` (the new label was untested and not true of a safety phone staff enrolled); the extension page's "Adopted" badge says "Not taken over yet" like the Phones page; two untested guards got tests (the model alone makes a safety line; the converted wording in `gdms adopt` is for this
organization's converted phone only); DEPLOY.md's runbook states the end state (Elevator and phone-less extensions stay Photon's, phone 100 is converted too), drops the "Try again" claim, and has a read-only check for phones converted by earlier code before the deploy.
Kept as it was: no backfill in migration 0022 (a guess about production data; the check says what to do if it finds a row).


## 2026-12-18 - A removal changes the extension's password unconditionally (branch `fix/removal-unconditional`, from main at a0aeabe; landed on main after review, not deployed)

Connor: "Why do we need to read the password from the engine before changing it? I don't think a compare is outright necessary if we just change the password no matter what." The goal of a removal is that the removed phone's credential stops working: a refusal leaves it alive (the worse outcome), a hand-set password being overwritten is harmless because PhotonVox then records the new one, and there is nothing to restore (the old password is meant to die). No production, CT 600/610, DNS or GDMS write; tests on LXC 800 (`VOX_TEST_PROJECT=photonvox-test-unc`).

- **What changed** (`app/phones/retire.py`, `app/engine/passwords.py`, both critical): `_rotate` seals a new random password in `password_rotation` (purpose `removal`, `old_sealed` empty) and then `passwords.set_password` writes it to the engine whatever it holds (row locked `for update`, exactly one row, directory cache cleared); `engine_secret` becomes the new one once the engine holds it. No read of the old password, so no dependency on `photonvox_extension_password` (H4), no compare, no "edited since" guard.
- **Rules kept**: sealed before the write; idempotent retry (a retry after a write that may have reached the engine writes the same sealed password again); `FOR UPDATE`; the rules that decide whether to rotate (shared, original, adopted, not enrolled, account not ours, safety line, no extension) are untouched; the GDMS account deletion after the device delete; no second reset or device delete on a retry.
- **Errors left for a removal**: the extension is not on the engine (says so; the record is dropped so a later phone is never re-keyed by it) and the engine did not answer (retry). The sentences about a one-time setup, an edit since PhotonVox set the password, or someone changing it are gone from the removal path (the add path and the conversion keep theirs, where they stay true).
- **Deleted**: `passwords.change_untouched`, `retire.SKEW_S`, `TRIED` (`engine_tried`), `NOTHING_WRITTEN`, `_held`, `_read_engine`, `_changed`, `_edited`, `_stopped`, and `convert._engine_to`'s `untouched_since` argument with its `blind` branch and the `engine_edited` code; with their tests (the old `tests/api/test_retire_held.py`, now `test_retire_unconditional.py`).
- **Unchanged**: the conversion's compare and undo (`convert._engine_to` still reads, compares and uses `passwords.change`; `engine_missing` for an extension the engine lacks is kept as it was).
- **Tests**: `tests/api/test_retire_unconditional.py`: with no read function and no held secret, with a hand-changed engine password (with and without the function, with and without `update_user`), a missing extension (held or not, record dropped, a later phone not re-keyed), a retry after a write that reached the engine (same password), an engine that does not answer, 207's half-done removal finished by Remove again with no second reset or device delete, a record the older code left, shared never rotated, the adapter (`set_password`: any row, the lock, missing/twice, errors cut to their kind, a login that cannot read the password), and the conversion's compare pinned.
- **Docs**: GDMS.md section 9, DEPLOY.md (H4 is needed only for conversion and for adding a second phone to a hand-built extension PhotonVox holds no password for and whose GDMS account is missing; what to do about 207 after the deploy).
- **Review fixes** (4 findings, all verified): (1) the connection is lazy, so an unreachable engine (or a refused write) failed inside `set_password` after the record was sealed and the record stayed `applying`; a second phone added for the extension was then called not shared and had its password changed. `PasswordError` now says whether the failure came at the commit (`sent`), and `_rotate` drops the record of a try that certainly wrote nothing (when no earlier try made it); a failure at the commit, or after the write (cache clear), keeps it. (2) A test now pins the domain half of the write's condition (another domain's extension of the same number is untouched); the docstring no longer claims `set_password` checks the managed list (the engine's row policies do). (3) The operator's remove-phone plan no longer says "compare-and-set". (4) A refused write (`not_allowed`, `not_installed`, `ProgrammingError`, `DataError`) is said as a refusal ("would not change extension N's password (kind). Ask Photon to look at it; Remove it again after that."), not as "did not answer"; DEPLOY.md's table says so.


## 2026-12-20 - A removal waits for the reset to finish before it deletes the device (branch `fix/removal-reset-order`, from main at b293e17; not merged, not deployed)

Connor: "improve the phone removal process." The first real removal (2026-12-17, docs/GDMS.md section 9) asked GDMS for a factory reset of an online phone (task 21213744, status 2 within the 45 s wait) and then deleted the device from GDMS at once; the task later read 4 and the phone was not wiped. The likely cause is that deleting the device orphaned the running task. The password (written unconditionally in the engine, nothing pushed to GDMS) is the real guarantee; the reset is best effort. This makes the best effort worth having, and honest.

- **The new order** (`enroll._remove`): `reset_requested` (task/add type 2, recorded at once with the task id and `requested_at`) -> (with the user: `user_unpublished`, the extension leaves the engine) -> `credential_done` (the password dies **at once**; it waits for nothing) -> `reset_checked` (**the wait**) -> `device_deleted` -> (with the user: `account_deleted`, `records`) -> `gdms_account_removed`. The old order was reset, a 45 s look, device, credential. Step names are the same; the list order is not (tests updated).
- **The wait** (`retire.watch`, critical): `task/list` first every 3 s, then every 10 s, until the task reads **3** (finished), or any status that is not "not over yet" (0, 1, 2 are; **4** and the rest end it), or its own window has passed (`endTime - startTime`, 300 s on the real rows, plus one look after it), or the operator's limit (`--reset-timeout`, now 5-330 s, default 330), or the device is gone. It measures from the **recorded** request time, so a restarted worker resumes (no second `task/add`), and one that was down past the window looks once and goes on. Never blocks for ever (a look limit holds even if the clock does not move), never fails the removal; a failed look is no evidence. No task id from GDMS: the phone alone is watched for 45 s.
- **Offline phone**: waited for the same way (the whole window) unless the operator says `--no-wait`. Decided because the password is already dead and the device holds only the old password, so waiting costs only time, and it is the only way a phone that reconnects inside the window can take the reset (Connor's hypothesis) and the only way to learn it. No web option to skip; `--no-wait` is operator-only and applies to a phone that was offline when asked (an online one is always waited for).
- **Honest words** (`rules.reset_words`): "The phone was reset (GDMS confirmed)." only on status 3; otherwise "GDMS did not confirm the reset (status N). The phone's password was changed so it cannot register; reset it by hand before it goes anywhere else." (the password sentence is adapted when the password was not changed; offline, skipped, no-task-id and device-gone have their own words). `rules._kept` no longer repeats "reset it by hand" (the reset's sentence says it).
- **Data for the rehearsal**: `enrollment.result.reset.statuses` = every change of (task status, device state) with the seconds since the request, plus `ended`, `waited_s`, `window_s`, `phone_online`. Every distinct status code GDMS uses will be in it.
- **Page**: the card says "Removing: resetting the phone, up to N minutes", the time so far (counted on the page), and "Its password is already changed." once `credential_done` (only when the password was changed or the extension removed). `enrollment.progress` in the card (`retire.progress`); the Remove dialog now says the wait can take up to 5 minutes and what an offline phone means.
- **Lease** (`enroll.run_one`): `LEASE_REMOVE_S` 600 -> **300**, renewed at every look (compare and set on the value the run holds, `LeaseLost` when another run took over: it stops and changes nothing more). A dead worker's removal is picked up within 5 minutes and goes on from the recorded time.
- **A new refusal** (needed by the new order): while a phone of a user is being removed its device is still in GDMS holding the extension's account, and a new phone's account step would edit that account to the extension's new password and GDMS would push it to the phone that is leaving. So a phone for that user is refused with 409 `phone_leaving` until the removal has finished (`rules.Choice.phone_leaving`).
- **Operator**: `gdms remove-phone ... [--reset-timeout 5-330] [--no-wait]`; the dry run lists the steps in the order they run. New **`gdms reset-probe <org> <MAC> [--dry-run] [--reset-timeout] [--no-wait]`**: asks the reset for one phone PhotonVox enrolled, **keeps the device**, waits like a removal, prints the statuses and the words; removes nothing, changes no password; refused for adopted, not-enrolled, safety-line and not-ready phones; one audit entry (`phone.reset_probed`).
- **Fake GDMS** (`tests/fake_gdms.py`): the task lifecycle as the real API showed it (1 waiting, 2 running, 3 finished, 4 ended; the 5-minute window; offline apply-on-connect; delete orphans the task to 4 and the task stays in the list), plus a `finish_after_window` switch (a finished reset only reads 3 once its window has closed). `GdmsClient.task_row` returns the whole row.
- **Unchanged rules**: adopted, not-enrolled, safety, shared and original phones are never reset or re-keyed (the same tests); one run at a time; the unconditional password write; no second reset or device delete on a retry (`retire.inherit`, which now also carries the recorded request time and statuses); Remove again; Hickory's adopted phones untouched.
- **Tests**: `tests/unit/test_retire_watch.py` (every way the wait ends, the status log, resume, the look bound, progress and words), `tests/api/test_removal_order.py` (call order asserted: the device is deleted only after the task read 3 and after the password died; status 4, window expiry, a status that reads 3 only after the window; offline never back, back inside the window with and without apply-on-connect; `--no-wait`, `--reset-timeout` and its clamps; a worker killed mid-wait resumes without a second task/add, and after the window looks once; the lease holds across a wait longer than the first lease and a run that lost it stops; the card and the page during the wait, `phone_leaving`; shared extension; a removal stopped at the password finished by Remove again; the probe's refusals, an online and an offline probe, nothing removed), and the existing removal tests updated for the new order and words. Web: the page's progress, the dialog's words.
- **Not proven**: everything about the real GDMS (docs/GDMS.md section 9, the rehearsal table P1, P2, A, B, B2, B3): whether 3 means wiped, whether 3 only comes at the end of the window, whether an offline phone takes the reset when it reconnects, what 0 and 1 mean, and whether GDMS throttles about 35 task/list looks over five minutes.

- **Review fixes (2026-12-20, 6 findings)**: (1) Remove again no longer reads an old reset's task: a reset asked for and not waited out whose window plus the look after it (`RESET_GRACE_S`) has passed is dropped by `retire.inherit` (which now takes the client for its clock) and a fresh one is asked for; a record without a time counts as stale; a finished wait or a deleted device is always carried. (2) A transient GDMS failure when the reset is to be asked no longer leaves the password alone: `_remove` kills the credential first (the user's extension too) and then lets the step retry. (3) `reset-probe` refuses an operator-converted phone (`not_added`: it needs a phone PhotonVox added itself) and a phone with a run queued (`busy`). (4) `rules.reset_words` no longer says "GDMS did not confirm the reset" for a reset that is not over (`ended` empty): "A factory reset was asked for and GDMS has not finished it yet...", on the card during the wait and in the operator's answer for a removal that stopped before it. (5) `remove-phone`'s answer now carries `reset_log` (code, why, task id and status, `ended`, `waited_s`, `window_s`, `statuses`), so the rehearsal's status log is where the doc says it is; GDMS.md and the usage text say so. (6) `RESET_GRACE_S` is pinned by two unit tests (a 3 at window + 8 s is seen; one at window + 25 s is not waited for) and the API window test asserts its tuple without the `or`.


## 2026-12-21 - A removed phone's line 1 is cleared in GDMS before the factory reset (not committed, not deployed)

The problem: a removal asked GDMS for the reset while the device still held the account on line 1, so the phone restarted blank, fetched its settings from GDMS and came back with the old account (the password was already dead on the engine, so it could not register, but it was not "like new"; docs/GDMS.md section 9, old question 5). Proven on the real GDMS and Connor's test GRP2602G the same day: `device/account/configuration` with `sipAccountDeviceList: []` is refused (50005 "Param invalid"); with `[{"sipAccountId": null, "accountIndex": 1}]` it is accepted, `device/account/status` then lists nothing, and the account is not deleted; the phone shows the account until it reloads or reboots; assign, clear with the null id, factory reset (type 2), task status 3 after about 108 s, and the phone came back with no account on line 1.

- **What changed**: `GdmsClient.unassign_line(mac, index=1)` (the null-id body; the proof is in its docstring and in `contract/gdms/samples/account-unassign.request.json`). New step `line_cleared` in `enroll._remove`, first, before `reset_requested`: `retire.clear_line` (critical module) runs only for a phone PhotonVox may reset (the conditions of `retire.ask`: `rules.leaving_refusal` is none and the operator did not say `--no-reset`); any other phone is not called and no step is recorded. The outcome is `result.line`: `cleared` (also `why` `gone` for 30000/30014/50025), or `not_cleared` with `gdms_code` (a refusal never blocks the removal: it is logged and recorded, and the words say the phone may come back with its old account). GDMS unreachable or its own service errors raise: the existing branch kills the credential anyway and the step is tried again like any other. The step order is now `line_cleared`, `reset_requested`, (`user_unpublished`), `credential_done`, `reset_checked`, `device_deleted`, (`account_deleted`, `records`), `gdms_account_removed`. It applies to a shared extension too (it detaches only this device's line).
- **Pressed again** (`retire.inherit`): a `cleared` line is carried like the other steps (not asked twice); a `not_cleared` one is not (the new removal tries it again); it also reads an earlier removal that stopped between the clearing and the reset.
- **Words** (`rules.line_words`, `reset_words(..., line)`, `credential_words(..., line)`, `_kept`): a `not_cleared` adds "GDMS would not clear the phone's line, so it may come back with its old account (its password no longer works)." to the reset's sentence (without the bracket where the password was not changed). Where the password stays (shared, original, account not ours) a confirmed reset after a cleared line now says "The phone was reset after its line was cleared in GDMS, so it should hold no password."; the old "may have loaded its settings again" stays for a refused clearing and for results written before this step. The card shows `line` in `enrollment.result` (the page only prints `reset` and `credential`, whose texts carry it).
- **Fake GDMS**: `unassigned`, the null-id clear (the account stays, the phone's `held` is untouched until it reloads), the empty list answers 50005, and the switch `returns_after_reset_s` (a wiped phone comes back that long after and fetches whatever lines GDMS still holds; a deleted device comes back blank).
- **Tests**: `tests/api/test_line_cleared.py` (the old order returns the account and the new one a blank phone; the order of calls; refusal; 30000/30014/50025; a phone not in GDMS; unreachable then retried once; pressed again after a stop; a refusal tried again; inherit's branches; shared extension (cleared, refused, reset not confirmed); a phone PhotonVox did not add; each reason `clear_line` calls nothing; the operator's `--no-wait` and `--no-reset`; the words), `tests/unit/test_gdms_client.py`, `tests/unit/test_gdms_contract.py`; every earlier test that asserted a removal's steps now expects `line_cleared` first.
- **Docs**: GDMS.md section 4 (the call) and section 9 (the order table, unreachable GDMS, pressed again, the words, what the result records, the observed timing, questions 5 and 6 answered).
- **Not done / open**: the operator's dry-run plan (`gdms remove-phone --dry-run`, app/phones/operator.py) does not list the new first step yet. A phone with `--no-reset` is not cleared. Other shapes of the clearing (an id of 0, no id) were not tried on the real GDMS; the answer for clearing a line that holds nothing is not known (a refusal would read `not_cleared`). Nothing was run against the real GDMS from here.

## 2026-12-23 - Moving a customer over from another provider: the plan, and a spreadsheet read into the draft (branch `feature/move-over`, from main at 7ea1891; not merged, not deployed)

Connor: the process for moving a business phone customer from another provider onto PhotonVox, a provider on Metaswitch first in mind. [MOVE-OVER.md](MOVE-OVER.md) is the plan, and its part 1, what is missing, is the part to read.

- **The importer** (`api/app/moveover/`, `api/app/routes/move_over.py`, `web/src/pages/MoveOver.tsx`), off unless `MOVE_OVER_IMPORT=true`: eight CSV tables of our own template, checked line by line, into the
  draft whole or not at all. It never publishes and never touches a phone, a carrier or GDMS. It adds only: what is in the draft stays, so the same files are read again on the day the numbers move.
- **911**: a site goes in only with a 911 number Photon holds for this organization, that rings somebody; an address that differs from PhotonVox's is an error; a new one waits for Photon staff.
- **People** go through the people table's importer (`app/document/importer.py`): one set of headings, rules and words, `contract/people/headings.json` for both sides.
- **No export of Metaswitch is read**: no public document shows one. `sources.py` says where it goes when somebody has seen a real file.
- **Not workbooks**: the API has no library that reads them.
- **Review (2026-12-24)**, merged with the people table (b8a0555) and main (8fa15f3). Put right:
  - *One set of rules.* The checker had its own words for names, extensions, outside-line digits and direct numbers, and two tests broke at the merge. They are the people table's now; a test sends thousands of lines through both. Both say who
    has an extension or a number already, and neither guesses between two sites with one name (a person's site is where 911 sends help).
  - *The same files a second time.* Two people with one name and no extension were added again, up to twice as many each time. A 911 number, hours or an outside-line digit that the file says otherwise were passed over in silence. What is new is
    listed by name, since a file from weeks ago brings back whoever was taken out meanwhile.
  - *911.* A site's 911 number could be one that goes to voicemail. Now an error; a menu, or voicemail after hours, is said.
  - *Names the engine would run* (VOX-ATK-2) in the mailboxes and paging groups of a file: refused on their line. A 911 address added at the same moment: refused in words (was a 500). A malformed request with half a character: a 422 on every
    route (was a 500). The button is no longer offered to somebody limited to some sites, whom the API refuses.
  - *The plan:* old phones are unplugged the evening the numbers are forwarded (a dispatcher could not call them back), a temporary number for each number that rings something of its own, Hickory's 911 area asked before anything, what to do when
    the old provider doesn't help, letters good for 60 days and kept for two years, and build plans for G1 and G2 (parts 14 and 15).

## 2026-12-23 - People are entered in a table, not typed as a list (branch `feature/people-table`, from main at 7ea1891; not merged, not deployed)

Connor: "One thing I'm not super big on is the bulk user input in the build a phone system flow. I don't like the type in a list method. It should probably be a table with columns of fields and the user can add or remove rows. It should validate on the fly."

- **The table** (`web/src/components/PeopleTable.tsx`, its rules in `web/src/lib/people.ts`) replaces the text box, its Check button and the review table in the wizard's People step and in Users -> Import users. Columns: name, extension, email, and direct number and site only where there is a choice (or where a paste brought one that must be put right). The importer never understood a phone, so there is no such column.
- **Rows**: a button, Enter (the next person, from any field) or Tab in the last field adds one; an empty last row lets Tab go on, so the keyboard is never trapped. Remove and Clear the table can be undone; a paste can be undone until something else is typed. Rows nobody is in are ignored.
- **The extension** is filled in with the next free one: after the last suggestion, or after the first number typed (200, then 201). It stays put while it is free and moves aside when somebody types that number. The API's own next free one now also passes door stations, paging groups and the site's outside-line digit.
- **Checking**: when a field is left or typing stops for 0.9 s; the message goes as soon as the field is right. A click finishes before a field it left speaks up, so the button under the pointer does not move. The rules are the API's (compared once by script over every extension from 0 to 109999, with and without an outside-line digit: no difference). 112 is allowed, as decided on 2026-12-22. An email two people share is a note, not an error: the API allows it and a shared mailbox is normal.
- **The main button** says how many rows need attention and goes to the first. Rows with problems are no longer left out silently: the page sends `strict`, and the API refuses the whole request with 422 `rows_need_attention` and every row's `errors` by column, which the table shows beside the field.
- **API** (`document/importer.py`, `routes/phone_system.py`), additive: rows carry `errors: [{field, message}]` beside `problems`; `strict` (default off) on `POST /phone-system/import` and `/phone-system/draft/template`. New refusals: an extension a door station or paging group has, one that starts with the site's outside-line digit, a direct number somebody has, an email over 320 characters. Each of these stopped the publish before (the last one the save).
- **Pasting**: tabs or commas, quotes, a header line in any order (First name and Last name are joined), or no header (by position, unless a column is plainly emails, extensions or numbers). Columns without a place are named. One value pasted into one field is left to the browser.
- **Fixed on the way**: the wizard's Check compared the people with the old draft, though the template replaces it: an extension somebody had in the old one was refused, and the main number as a direct number was refused in Check and taken afterward.
- **Kept while the tab is open** (session storage, by person and organization): everything entered in the wizard and in Import users survives Back, closing the dialog and a reload; "Start over" clears it. It is removed once the people are added.
- **Limits**: 200 rows in the wizard (its template puts everybody in one ring group, which holds 200), 500 in Import users.
- **Review (2026-12-24)**, against the real API in Chromium. Merged with VOX-ATK-2 first: a name the phone engine would run is refused on its row, by the table (`lib/users.ts` `runs`, also in Add and Edit user; a name
  that is stored already may stay) and by the API with its column. Put right:
  - *Nobody twice, nobody lost.* When the answer to a save is lost, the page reads the phone system again: if they are all in, it is done. People keep the extensions they were sent with, so a reload never offers to add them a second
    time under the next ones. While a save is under way the table takes no typing (it would not have been sent). Two saves at the same moment: the routes that change the draft hold the phone system's row (`_to_change`), where one of two
    imports that were both answered "added" was gone before. `draft/template` takes `based_on`: an old wizard tab no longer replaces what somebody saved meanwhile, unless the button is pressed again.
  - *Said, not dropped.* Rows of a paste that did not fit are named until they are dealt with (the message went with the next key). An import into a ring group that is full or gone says so (it said "fields that are not valid", or nothing).
  - *Pasting* knows headings by their words ("Employee Name", "Phone Ext.", "Voicemail E-mail"), passes over a title above them and leaves out the sheet's own row numbers. "Phone Ext." used to be left out, and everybody got a new extension.
  - *Someone limited to some sites* is not offered a ring group in Import users, nor a template: both are the whole organization's, and the API refused them only at the end.


## 2026-12-23 - Yealink phones, behind a setting that is off (branch `feature/yealink`, from main at 7ea1891; not merged, not deployed, no real phone yet)

Connor: "Let's start working on building support for them." The first models are the T4 S series with EXP40 modules and the CP960, which many offices have. The design, the
sources and the bench list are docs/YEALINK.md.

- **PhotonVox writes the phones' settings itself** and serves each phone its own file at an address only it has, with a name and password of its own. Yealink's cloud is used for its redirect service only, so no SIP
  password goes there. Chosen over their management cloud because it works for phones that are on a desk already, without a reset, and because nothing has to be pushed.
- **One "phone", two providers**: `phone.vendor` and `app/phones/provider.py`. GDMS's steps are where they were (`enroll._add`, `enroll._remove`), behind the interface; its answers, calls and cards are unchanged
  (`test_a_grandstream_phone_is_as_it_was`, and every phone test there was).
- **A site's move address**: the old provider puts one address into all of a site's phones; each phone is told its own there, once, and only at the site's own internet address. No visit.
- **Entering a phone at the redirect service takes it from whoever has it**, says Yealink, without asking anybody. So PhotonVox asks first.
- **Found on the way**: a phone's boot file with `overwrite_mode = 0` *keeps* what our file leaves blank, so clearing a removed phone, or the old provider's dial rules, only works with 1; the phones check a server's
  certificate but not its name by default; and paging may need one more header for Yealink (docs/YEALINK.md §6.9).
- **Buttons** beside the phone's own line wait for feature/phone-buttons; `app/yealink/buttons.py` `lines` is where it joins, `app/phones/yealink.py` `buttons_of` where it hands over a phone's layout.


## 2026-12-23 - The buttons on desk phones (branch feature/phone-buttons, off, not deployed)

Connor: "We might as well start work on it now." The page where people say what the buttons on their desk phones do, and put them on the phones. docs/PHONE-BUTTONS.md has all of it; here is why it is as it is.

- **The layouts are beside the phone system's document, not in it.** A button changes nothing on the engine, so it should not need a publish, wait for a hold, or make a document an older PhotonVox can't read. They have versions of
  their own, one row per save, that the API's database role can't change.
- **Nothing reaches a phone but one person's yes for that phone**, on exactly what they were shown. Hickory's buttons were set by hand and GDMS can't be asked for them, so "we don't know what is on it" is a state of its own, and such a phone is never
  ticked beforehand.
- **What Grandstream's own parameter lists said that its guides don't:** every key has to be written, also the empty ones ("Skipping one will remove everything after that VPK"); a GRP260x has as many lines as it has line keys unless it is put in account
  mode, so a phone full of lamps could not have made a second call; a press on a ringing colleague dials `**101` by default, which we left out of the engine on purpose; and a lamp shows who the colleague is talking to unless it is told not to. The file
  carries four settings for these and nothing else.
- **911:** refused on a button in any form, for every make, and as a label. A phone may restart when it takes its buttons (Grandstream doesn't say), so the page says that nobody can call meanwhile, and PhotonVox waits while the phone is on a call.
- **Found while reading:** FreeSWITCH checks the password of a phone that asks for a lamp, but by its source not that the lamp is in its own organization. To be tried on staging; it is so today, without this. `*8<extension>` (one phone's speaker) asks for a
  PIN nobody has, so intercom isn't offered.
- **Not proven:** everything about a real phone. The bench list is section 7.
- **Reviewed 2026-12-26.** No phone is ticked beforehand any more, not even one that has our buttons: somebody may have changed one on the phone itself. Grandstream does document restarts after all: a phone takes a file without one unless it is told to (`P22421`) or a setting needs it. The page keeps its
  warning until the bench has seen it. Its "User Protection" (`P9996`) keeps a key somebody set by hand from us and from GDMS. GDMS is asked by one client a turn, its silence ends the turn, its upload limit is waited for. Nothing is lost on a slow server.


## 2026-12-26 - The reviewed branches together, for one deploy (branch `next`, from main at 8fa15f3; not deployed)

In it: the people table, Yealink phones, the second way out for 911, the UX fixes, the spreadsheet for moving a customer over, and the buttons on desk phones, Yealink's too. Yealink phones, the spreadsheet, the buttons and the
second way out are off until somebody switches them on.

- **Migrations** in one chain: 0031, 0032 (911), 0033 (Yealink), 0034 (the buttons). Once this is deployed their order is fixed, and a later one follows the last one deployed.
- **What git didn't see:** 911's second way changed `_kept` to take the whole stored draft by name (`stored=`), and the spreadsheet's save still called it the old way. It would have failed at the first save.
- **Hickory's shape,** built by the version that wrote its engine: this version writes nothing while it is held, the same 15 rows wait as with 8fa15f3, and 8fa15f3 and the images kept as `before-911` both work on the new schema.
- **The sentences about 911** are the ones Connor approved on 2026-12-26 (branch `fix/911-wording`): no promise that a call goes through, and nothing said about what the operator sees.
- **Not in it:** what belongs to the engine evening (feature/engine-follow-me, whose scripts are live since 2026-12-24, and the gateway and database commits of fix/attack).

## 2026-12-27 - Moving numbers in from another provider, the server side (branch feature/porting, off, not deployed)

Connor asked for it on that day. Photon staff move a customer's numbers from the old provider to Photon's Telnyx account, and the customer sees how it stands. docs/PORTING.md has all of it; here is why it is as it is.

- **The number is in the stock before it is ours,** as `porting`. Calls come from the first minute after the move, so it must be in the published phone system days before; and nothing may show it until then, above all no 911 call: the dispatcher would see the
  old provider's address. That a number may ring and not be shown was true of the compiler's rules already. New are its own sentence, and that the people table, the spreadsheet and Number stock know it too.
- **"Ported" isn't taken for "here".** By its description Telnyx can list a number that is still on its way (`port-pending`) on the account, so found is not enough. It is ours when it reads `active` and is on our connection, after we put it there and read it back.
- **What Telnyx's sandbox taught that its description says otherwise:** changing one field of a group empties the others (a new name would have lost the account number, a new letter the bill); the same order asked for twice is two orders; and a deleted order, asked
  for by its id, is answered with somebody's made-up one. So whole groups only, a lost answer is looked up by our reference, and what is read by its id counts only with that reference on it.
- **Sending is still only from the description.** The sandbox refuses every order there and doesn't say what it misses. What can't be known before a first real refusal: whether a correction alone is enough. The page has "send it again", and it sends nothing that Telnyx
  shows as under way.
- **One transfer can be several orders,** each with a letter of its own. While one is refused and another has its day, a new day goes to the refused one alone.
- **Found on the way:** the proxy stops a request at 2 MB, and a scanned letter is larger; the web server's log would have named the customer's file.
