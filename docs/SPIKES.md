# PhotonVox: what the engine does, measured (spikes)

Findings of 2026-11 and 2026-12 on the staging engine, kept because the design and the code cite them as evidence; the product is built on them since. The prototype code
is in `engine/spike/` and `spikes/`. What an engine runs today is in [ENGINE.md](ENGINE.md). Each section says how it was found, what was measured, and what it decides.

## 1. The engine write path

**Question:** for each object the compiler writes, how FusionPBX's own page writes it; whether this version has a usable API
of its own; a prototype write of each, proven by a SIPp call.

**Setup (2026-11-13).** Staging engine `vox-staging` (FusionPBX 5.5.12, FreeSWITCH 1.11.1: docs/ENGINE.md). A test domain `spike.vox.test`.
The SIPp upstream on LXC 800 (`scripts/sipp.sh`, image `photonvox-sipp:3.6.1`) plays the carrier on 10.10.0.80:5070 and the callers; SIPp
"phones" register as extensions and answer. Tools, in `engine/spike/`:
- `page.mjs` drives FusionPBX's own pages in headless Chromium as its admin (fills the form, presses Save), so every row below was written by
  FusionPBX itself;
- `snapshot.py` saves every `v_*` table by primary key on staging and diffs two snapshots, so the rows each page wrote are exact.

### 1a. What each page writes (measured)

| Object (page) | Rows written | Dial plan | Proven by |
|---|---|---|---|
| Domain (`core/domains`) | `v_domains`; **31 dial plans in the domain's context** and 1 in `conf-xfer@<domain>`, with 335 detail rows (the domain's copy of FusionPBX's standard dial plans: caller ID, call block, recordings, voicemail, paging, valet park, DISA (disabled) and more) | the standard set | the calls below, all in that domain |
| Gateway (`app/gateways`) | `v_gateways` (global: `domain_uuid` empty); no file; FreeSWITCH names the gateway by its uuid (`external::<uuid>`) and it is live at once (`NOREG` for IP authentication) | none | outbound calls |
| Upstream's address (`app/access_controls`) | `v_access_control_nodes` (allow `10.10.0.80/32`) in the `providers` list; the page reloads the list (`acl 10.10.0.80 providers` = true at once) | none | inbound calls: **without it the external profile challenges the carrier (407) and refuses it (403)** |
| Extension (`app/extensions`) | `v_extensions` (a generated 20-character SIP password; `accountcode` = domain; `user_context` = domain) and **`v_voicemails`** (box = extension, the PIN given) in the same save | none (the domain's standard dial plans route to it) | a SIPp phone registered as 1001; calls in and out |
| Outbound route (`app/dialplan_outbound`) | per route: a dial plan named `<gateway>.<pattern name>` (`app_uuid` 8c914ec3…, the order given) with ~20 detail rows, **and another `call_direction-outbound` dial plan (order 22) each time** | conditions `${user_exists}`=false, `${toll_allow}` (if set), `destination_number`; actions set caller ID, `continue_on_fail`, bridge `sofia/gateway/<uuid>/$1`; some rows written disabled (accountcode header, call date, limit, PIN) | national and 911 calls reached the upstream |
| Inbound number (`app/destinations`) | `v_destinations` (number, `destination_number_regex` `^\+(12125550100)$`, `destination_actions` JSON and the first action in `destination_app`/`destination_data`) and a **public-context dial plan named after the number** with 2 detail rows | sets `domain_uuid`, `domain_name`, `call_direction=inbound`, then the action | upstream → number → phone 1001 answered |
| Ring group (`app/ring_groups`) | `v_ring_groups`, `v_ring_group_destinations` (one per member) and a dial plan (order 101) **with `dialplan_xml` only, no detail rows** | `ring_ready`, `ring_group_uuid`, then `lua app.lua ring_groups` | upstream → number → ring group 2000 → both phones rang at once, one answered |
| IVR menu (`app/ivr_menus`) | `v_ivr_menus`, `v_ivr_menu_options` (action `menu-exec-app`, param `transfer 2000 XML <domain>`), a dial plan (order 101, XML only) | answer, sleep 1 s, `ivr <uuid>`, then the exit action | upstream → number → menu; no key pressed → timeout → exit to 1002, which rang (pressing a key: not yet tested) |
| Time condition (`app/time_conditions`) | a dial plan (`app_uuid` 4b821450…, order 300) and 5 detail rows; no table of its own | `<condition wday="1-7" break="never">` → the open action; a second `destination_number` condition → the closed action | upstream → number → time condition (every day) → 1001 rang, 1002 did not |

### 1b. Traps found

- **Call classes are matched as unanchored regular expressions.** The extension page stores the field `national,toll_free` as
  `national:toll_free`; a route's condition is `${toll_allow}` matched against the class name as a regex. `national` therefore also matches an
  extension whose classes include `international-44`. The compiler must write anchored expressions (`(^|:)national(:|$)`) and the colon form.
- **The 911 route is special in FusionPBX:** for a pattern containing 911 the page sets `effective_caller_id_name/number` from the extension's
  `emergency_caller_id_*` instead of the outbound ones. Our compiler already sets an emergency caller ID per extension; the route must use it the
  same way.
- **Every outbound route the page adds also adds a `call_direction-outbound` dial plan** (two routes, two copies, same content). Harmless; the
  adapter should write one per domain, not one per route.
- **Creating a domain also wrote 72 empty `v_dialplans` rows** (every column null but the uuid and insert date). Apparently a FusionPBX 5.5.12
  bug; harmless to calls; the adapter must not copy it, and drift checks must ignore rows with no domain and no context.
- **Caller ID reaches the carrier in `Remote-Party-ID`** (`"Spike Office" <sip:+12125550100@…>`); the From user is the gateway's username.
  Which header HTC reads is a question for HTC (P-Asserted-Identity is the usual one).
- **Inbound numbers match exactly as stored** (`^\+(12125550100)$`): the form the carrier delivers (E.164 with `+`, 11 digits, 10 digits) must
  be known per upstream, and the adapter writes that form.
- **Each domain's standard dial plans include eavesdrop and call intercept, enabled** (DISA is present but disabled). Whether integrators'
  customers should have them on is a defaults question (§15).

### 1c. Direct writes (the adapter's way): proven

A second domain, `proto.vox.test`, was written **without FusionPBX's pages**, by `engine/spike/direct.py` (SQL in one transaction, rows and
XML copied from what the pages wrote), and proven by `engine/spike/prove.sh`: **20 of 20 checks pass** (2026-11-13).

| Object | How it was written | Made live by | Proven |
|---|---|---|---|
| Domain | insert `v_domains`, then FusionPBX's own `php core/upgrade/upgrade.php --defaults` as `www-data` (1.1 s) | the same | it wrote the domain's 32 standard dial plans exactly as the domain page does |
| Gateway | insert `v_gateways` | delete `<hostname>.configuration.sofia.conf`, `sofia profile external rescan` | live at once; calls left by it |
| Upstream's address | insert/delete `v_access_control_nodes` | delete `configuration.acl.conf`, `reloadacl` | `acl 10.10.0.80 providers` true/false |
| Extension and voicemail box | insert `v_extensions` and `v_voicemails` | delete `directory.<ext>@<domain>` | registered; calls in and out |
| Outbound routes | one `v_dialplans` row each, `dialplan_xml` only; one `call_direction-outbound` per domain | delete `dialplan.<domain>` | national call with the outbound caller ID; 911 with the **emergency** caller ID; an extension without the class **refused** (anchored match), and nothing reached the upstream; 911 from it allowed |
| Inbound numbers | `v_destinations` + public `v_dialplans` row describing the same number | delete `dialplan.public.<number>` in each form a carrier may send (`+1…`, `1…`, 10 digits) | upstream → each number → its target |
| Ring group | `v_ring_groups`, `v_ring_group_destinations`, its dial plan | delete `dialplan.<domain>` | both phones rang |
| IVR menu | `v_ivr_menus`, `v_ivr_menu_options`, its dial plan | delete `dialplan.<domain>`, `configuration.ivr.conf.<uuid>` | key 1 (SIP INFO) → the ring group rang |
| Time condition | its dial plan | delete `dialplan.<domain>` | Monday–Thursday hours on a Friday → closed → 2002 rang, 2001 did not |

What it settles (with the source study of FusionPBX 5.5.12, kept outside git; its findings are folded in here):
- **FreeSWITCH reads only `v_dialplans.dialplan_xml` at call time**; `v_dialplan_details` serves FusionPBX's editor. A direct write must
  write the XML; detail rows matter only if FusionPBX's screens are used to view or re-save those dial plans (a re-save regenerates the XML
  from details, which would erase a dial plan written without them). **Recommendation:** the adapter writes the detail rows too for the kinds
  that have them (routes, inbound numbers, time conditions), so FusionPBX's screens show the truth; drift detection catches any re-save.
- **The cache is files that never expire** (`/var/cache/fusionpbx`, both PHP and Lua set to `file` on this install). After each publish the
  adapter (through vox-agent) deletes exactly the keys above; no restart and no `reloadxml` is needed except the profile rescan for gateways.
  Some pages delete the wrong key (adding an extension deletes the next number's directory entry; the voicemail page deletes none); the adapter
  must not copy that.
- **Inbound numbers (the known trap), precisely:** in this install's `single` mode, a public dial plan is loaded only if a `v_destinations` row
  points at it **and** its number columns equal the incoming number; the regex in the XML must also match it. The adapter writes both from one
  value and the publish check calls every number (ARCHITECTURE §5).
- **Superseded 2026-12-12 (docs/ENGINE.md, "A new domain"): PhotonVox now writes a new domain's standard rows itself, for that domain
  only, from a contract recorded from `--defaults`; the global command is no longer run.** As found here:
  **new domains are seeded by FusionPBX's own `--defaults`**, not by copying rows. It runs every application's defaults for every domain: on
  staging it also deleted the 72 empty dial plan rows the domain page had left and normalized a few null columns elsewhere. It is idempotent and
  is FusionPBX's own upgrade step, but on a production instance it touches every domain, so vox-agent runs it as one operation per publish of a
  new domain and the drift check runs after it.
- **Columns the pages fill that a direct write must fill too:** `insert_date` (and `insert_user`: left null here; the adapter can use a
  FusionPBX user of its own), the colon form of `toll_allow`, plaintext SIP and voicemail passwords (FusionPBX stores them so; they stay in the
  engine and PhotonVox keeps its own encrypted copy), `accountcode` and `user_context` = the domain. Pages also add a `v_database_transactions`
  row per save (FusionPBX's change log); the adapter keeps its own audit instead (open: whether to write theirs too).
- **The providers list applies to the internal profile as well** (FusionPBX's default): a phone at a carrier's address skips authentication.
  Harmless while carriers' addresses never host phones; staging's tests take the upstream's address out of the list for outbound tests.

Not covered yet: the voicemail page on its own (the extension page writes the same row), caller-ID name delivery to HTC (`Remote-Party-ID`
vs `P-Asserted-Identity`: HTC's answer), holidays and date ranges in time conditions, a publish that changes or removes objects (the same
writes plus deletes; next, with vox-agent's first version), and what FusionPBX's editor shows for XML-only dial plans.

### 1d. FusionPBX's own API

**None for writing** in 5.5.12: no REST or JSON write endpoints (the JSON pages are read-only lookups). What exists: any page accepts an
API key (`?key=` on a user's 32-character key) but still needs the form's CSRF token, so it is page automation; CSV import pages for
extensions, destinations and voicemail; the CLI `upgrade.php` (`--defaults`, `--schema`, `--permissions`, `--services`); PHP classes that
assume a logged-in session. **Decision taken by the spike: write the database directly** (as ARCHITECTURE §5 planned), seed domains with
`--defaults`, and clear the cache keys through vox-agent. Page automation stays a tool for the spike only.

### 1e. Tools and how to rerun

- `scripts/sipp.sh build` (image `photonvox-sipp:3.6.1`, 121 MB, on LXC 800 in `/root/vox-test/sipp`), then `engine/spike/prove.sh` after
  `python3 engine/spike/direct.py` is applied on staging (§1c). Containers are named `vox-sipp-*`, labeled `com.photonvox.owner=photonvox-tests`,
  removed when they exit; `scripts/sipp.sh clean` removes the logs, `clean --image` the image too.
- `scripts/staging-check.sh` was also proven to fail on a gateway that is not the SIPp upstream (one added to the database, then removed).

### 1f. Found while building the adapter (Step 3, 2026-11-13)

- **FusionPBX's database is SQL_ASCII** (as created by its install script): without a client encoding, psycopg returns text as bytes. The
  adapter connects with `client_encoding=utf8`, which is what FusionPBX's PHP reads and writes.
- **No foreign keys** in FusionPBX's tables: the adapter orders its own inserts (parents first) and deletes (children first).
- **Time conditions follow the `timezone` channel variable**, set inline as the dial plan's first action: proven by two numbers with the same
  hours, one written for Los Angeles time and one in UTC (open and closed at the same moment).
- **No text-to-speech module is built** (`mod_flite` is not loaded): a menu's greeting cannot be spoken from the document's text. Menus answer
  and take keys silently until recorded greetings arrive (or `mod_flite` or a TTS service is added: a decision for Step 3's recordings work).
- **Not-registered forwarding** (FusionPBX's `forward_user_not_registered_*`) transfers in the domain's context, so "unreachable: none"
  forwards to a one-line PhotonVox dial plan that hangs up; "voicemail" is FusionPBX's default.
- **A carrier's number forms:** one destination row with `destination_prefix = 1` and the 10-digit number matches `+1N`, `1N` and `N` in single
  mode; all three were called on staging.

## 2. Phase A spikes (A0): the PhotonVox app's calling (started 2026-12-11)

These are the A0 spikes that need no phones or accounts; the push, CallKit/Telecom
and 911-handoff spikes wait for GATE A0a (an iPhone, an Android phone, a Mac or Xcode Cloud).

### 2a. FreeSWITCH terminates WebRTC media (decision 21): proven on staging

**How:** a headless Chromium (Playwright, a 440/660 Hz tone file as the microphone) running JsSIP 3.10.1 registered over WSS to staging's
`internal` profile, as extensions 9001–9010 of `spike.vox.test`. `spikes/a0-webrtc/call.mjs` (one call, stats) and `load.sh` (N calls, CPU).
JsSIP only stands in for the app here: the app never speaks SIP (decision 21); this proves FreeSWITCH's half.

**Staging changes (2026-12-11, staging only; backups `*.bak-webrtc-20261211T191314Z`):** `mod_opus` loaded (a `v_modules` row and
`modules.conf.xml`); `OPUS` appended to `global_codec_prefs` (last, so desk phones' and the demo's choices do not change; an offer that lists Opus
first, as browsers do, gets Opus by the `generous` negotiation); the internal profile's `wss-binding :7443` switched on (FusionPBX ships it off;
the self-signed `wss.pem` from the install); `apply-candidate-acl rfc1918.auto` on the internal profile (below). Extensions 9001–9010 in
`spike.vox.test`, passwords in `~/.config/photonvox/spike-webrtc.env` (mode 600). The SIPp echo for the G.711 leg: container
`vox-spike-a0-echo` on LXC 800 (10.10.0.80:5199, `-rtp_echo`); remove with `docker rm -f vox-spike-a0-echo`.

**Measured:**

| What | Result |
|---|---|
| Browser → FreeSWITCH (`*9196` echo, `*9664` hold music) | Registered in 45–60 ms; answered 300–340 ms after dialing; ICE connected 10–30 ms after answer; `audio/opus` 48 kHz both ways; DTLS 1.2 (`FEFD`), `SRTP_AES128_CM_HMAC_SHA1_80`; 0 packets lost; the echo returns the tone (peak 0.79), hold music audible |
| FreeSWITCH → browser (`originate user/9002@spike.vox.test`) | FreeSWITCH sends a WebRTC offer to a WSS registration by itself; answered, ICE connected 60 ms after answer, tone heard |
| 8 concurrent calls, browser Opus ↔ SIPp PCMU echo (transcoded both ways) | all 8 with audio back from the G.711 side, 0 lost; FreeSWITCH from 1% to **21% of one core: about 2.5% per call** |
| The same 8 calls with PCMU on the browser leg (DTLS-SRTP, no transcoding) | 1% to 5%: about 0.5% per call |

CPU: staging's host, an AMD Ryzen 3 PRO 5350GE (a 35 W part). **Opus ↔ G.711 costs about 2% of a core per call over plain DTLS-SRTP: one core
carries about 40 app calls.** Transcoding is not a capacity concern at R2's sizes (§5 counts it).

**Found:**
- **FreeSWITCH accepts only ICE candidates that match its candidate ACL, `wan.auto` by default** (public addresses only), and **cannot resolve
  the mDNS `.local` host candidates** browsers send to hide local addresses. With neither, the call fails `488 Incompatible SDP` ("no suitable
  candidates found"). In production the app must always gather a **server-reflexive candidate (STUN) or a relay (TURN)**: the gateway's ICE
  servers (coturn on each instance) give both, so `wan.auto` stays. Staging is all private addresses, hence `rfc1918.auto` there only.
- **FreeSWITCH learns the client's NAT'd address from its STUN checks** ("Auto Changing audio stun/rtp/dtls port from 172.16.5.2 to
  10.10.0.11"): the runner's host candidate was unreachable, its peer-reflexive address worked. Symmetric NAT on the client side is fine.
- **Chrome's Local Network Access checks** block a page on a public origin from opening a WebSocket to a private address
  (`ERR_BLOCKED_BY_LOCAL_NETWORK_ACCESS_CHECKS`). The gateway's public address (`gw-a.<infra>`, decision 21) is required, not just tidy; a
  partner's on-site gateway on a LAN address would need Chrome's local-network permission.
- **Changing `wss-binding` needs the profile restarted, and `sofia profile internal restart` hung** while two demo calls were up: the
  profile never came back, a later `start` half-started and kept port 5060, and only `systemctl restart freeswitch` recovered (the demo was
  down about 3 minutes, 19:13–19:16 UTC; all 22 phones re-registered by themselves). FusionPBX also caches the generated `sofia.conf` as
  `<hostname>.configuration.sofia.conf` in `/var/cache/fusionpbx/`; a stale copy reloads the old profile. **For the live engine: enable WSS in a
  maintenance window with a FreeSWITCH restart, never a profile restart, and clear that cache file first.** Candidate ACL changes apply with
  `sofia profile internal rescan` (no restart).

### 2b. The gateway prototype (decisions 21, 22): proven on staging

**How:** `spikes/a0-gateway/main.go` (Go 1.27.5, `github.com/emiago/sipgo` v1.7.5, BSD-2-Clause; `github.com/coder/websocket`), about 300
lines. Towards FreeSWITCH it is a SIP user agent over **WSS** (staging's `internal` profile, 7443): it registers the device's contact to
extension 9001 with the extension's password (read from the spike's env file, held only by the gateway), takes that registration's INVITEs,
CANCELs and BYEs, and places the device's own calls. Towards the device it speaks a 6-message JSON protocol over its own WebSocket. The
device, `spikes/a0-gateway/device.mjs`, is a headless Chromium with **a plain `RTCPeerConnection` and no SIP at all**. The desk phone in the
ring-together tests is `call.mjs` (JsSIP) registered to the same extension with an answer delay.

**Measured:**

| What | Result |
|---|---|
| The gateway's registration (REGISTER, 401, digest) | 44–50 ms; FreeSWITCH stores it as a WebSocket contact (`transport=ws;fs_nat=yes;fs_path=…`) |
| Incoming call to the app (`originate user/9001 &echo`) | FreeSWITCH sends the gateway **a full WebRTC offer** (DTLS fingerprint, ICE, Opus) because the registration came over a WebSocket; 180 at once; **200 OK 130 ms after the INVITE** (the device's setRemoteDescription, answer and ICE gathering); ICE connected 70 ms later; echo heard (peak 0.84), 0 lost |
| Outgoing call from the app (`*9196`) | the device's offer through the gateway (407, digest, INVITE again): **answered 53 ms after the device sent it**; Opus; echo heard; 0 lost |
| Hang-up from either side | BYE from the device through the gateway, BYE from FreeSWITCH to the device; nothing left on FreeSWITCH |
| **Ring together, the desk phone answers first** (desk at 1.5 s, app would at 4 s) | the desk phone has the call with audio; the gateway sees the CANCEL 1.7 s after the INVITE and tells the device, which stops ringing |
| **Ring together, the app answers first** (app at 1 s, desk would at 4 s) | the app has the call (Opus, audio); the desk phone gets CANCEL |

**Found:**
- **Decision 21 holds.** The gateway never touches media and never parses SDP: FreeSWITCH builds and terminates the WebRTC side itself as
  soon as the gateway's registration arrives over a WebSocket. **In production the gateway should speak SIP over WS on localhost** (it sits
  beside FreeSWITCH, decision 21) rather than WSS on the network.
- **Pin every in-dialog request to the gateway's FreeSWITCH connection.** FreeSWITCH's Contact in a call over WebSocket is its UDP address
  (`sip:…@10.10.0.60:5060;transport=udp`); sipgo follows it, so the ACK never reached FreeSWITCH, which resent its 200 OK for 30 s and hung up.
  The prototype rewrites that Contact to its own connection (`pin()`); browsers' SIP stacks do the same implicitly (one socket).
- **Codec order for calls to the app.** FreeSWITCH's offer follows its codec list (G.722 before Opus, §2a) and Chrome picks the first it
  supports: the app got **G.722**. With Opus first on that leg (`absolute_codec_string=OPUS,G722,PCMU` in the test) it gets Opus.
  **Proposal for A1:** a separate sofia profile for apps (`apps`): its WS bound to localhost only, Opus first in its codec lists,
  `apply-candidate-acl wan.auto`, its own registrations. The desk phones' `internal` profile then never changes, so enabling apps on the live
  engine is adding a profile (a FreeSWITCH restart in a window, §2a), not editing the profile live customers' phones use. To verify in A1:
  `user/<ext>` rings contacts on both profiles at once (FusionPBX's dial string uses `sofia_contact */…`, which searches every profile).
- sipgo handled everything the prototype needed: REGISTER and INVITE digest (401 and 407), requests arriving on the client's own WSS
  connection, CANCEL (the server transaction ends; `tx.Done()`), dialogs both ways. Its WSS dialer took FreeSWITCH's self-signed certificate
  only with `InsecureSkipVerify` (spike only).

### 2c. TURN for networks that block UDP: proven on staging

**How:** coturn 4.7.0 (Docker, `vox-spike-a0-turn` on LXC 800, config `/root/vox-spike-turn/`, self-signed certificate) with
**`use-auth-secret`**: time-limited REST credentials (username `<expiry>:<user>`, password base64 HMAC-SHA1 of it with the shared secret),
the form the gateway will issue per call (decision 21). Secret in the spike's env file. The browser forced to **relay only**
(`iceTransportPolicy: relay`) and to reach coturn over **TCP** (3478) or **TLS** (5349): the UDP-blocked case. Remove with
`docker rm -f vox-spike-a0-turn && rm -r /root/vox-spike-turn` on LXC 800.

| What | Result |
|---|---|
| Relay over TCP (`turn:…:3478?transport=tcp`) | connected in 320 ms; local candidate `relay`, relayed over TCP, coturn to FreeSWITCH over UDP; Opus echo heard; 0 lost; RTT 39 ms (direct: 21 ms) |
| Relay over TLS (`turns:…:5349`) | connected in 290 ms; relayed over TLS; echo heard; 0 lost; RTT 44 ms |

**Not yet shown:** TURN on **443** (production plan, decision 21): on an engine instance 443 is FusionPBX's web pages, so coturn needs its own
address or the pages move; a decision for GATE A1a. A real network that drops UDP (forced here by the relay-only policy), and a real
certificate (Chrome took the self-signed one only because the spike turns certificate errors off).

### 2d. Still open in A0 (needs GATE A0a)

Push wake-ups (APNs VoIP + CallKit, FCM + Telecom) with timings, `react-native-webrtc` with CallKit's audio session, and the 911 handoff on
real phones need an iPhone, an Android phone and a Mac or Xcode Cloud (and, for push, the Apple and Google accounts, GATE A3a).

### 2e. Facts read for A1 (L0, 2026-12-11; read only on CT 610, nothing changed)

| Fact | Answer | How it was read |
|---|---|---|
| Extensions' own dial string | **All 84 rows `NULL`** (PhotonVox-built and FusionPBX-built alike) | `select … dial_string is null … from v_extensions` |
| The dial string used when the row's is empty | `v_default_settings` `domain/dial_string` (enabled): `{sip_invite_domain=${domain_name},leg_timeout=${call_timeout},presence_id=${dialed_user}@${dialed_domain}}${sofia_contact(*/${dialed_user}@${dialed_domain})}`. No domain settings override it. `directory.lua` uses a row's `dial_string` **verbatim** when it is non-empty; do not disturb gives `error/user_busy` first | `v_default_settings`, `v_domain_settings`; `/usr/share/freeswitch/scripts/app/xml_handler/resources/scripts/directory/directory.lua` lines 216–219 and 454–465 |
| Consequence for "app only" (A1-PLAN D10) | the extension's `dial_string` = the default with `sofia_contact(apps/${dialed_user}@${dialed_domain})` in place of `*/`; `*/` already reaches contacts on every profile (spike 2b rang both) | as above |
| `internal`'s enabled settings | `apply-candidate-acl=rfc1918.auto` (spike 2a), **`apply-inbound-acl=providers`** (10.10.0.80/32: SIPp upstream skips auth), `apply-nat-acl=nat.auto`, `auth-calls=true`, `challenge-realm=auto_to`, `context=public`, `inbound-codec-negotiation=generous`, codec prefs `$${global_codec_prefs}`, `local-network-acl=localnet.auto`, `manage-presence=true`, `NDLB-force-rport=safe`, `rtp-ip`/`sip-ip`=`$${local_ip_v4}`, `ext-*-ip`=`$${external_*_ip}`, `sip-port=5060`, `wss-binding=:7443` (spike 2a), TLS off. **No `multiple-registrations` row**, yet two contacts per extension worked (spike 2b). The `apps` profile must **not** copy `apply-inbound-acl` | `v_sip_profile_settings` (password-like rows left out) |
| Profile tables | `v_sip_profiles(sip_profile_uuid, name, hostname, enabled, description, insert/update)`, `v_sip_profile_settings(…_setting_uuid, sip_profile_uuid, name, value, enabled, description, …)`, `v_sip_profile_domains(…_domain_uuid, sip_profile_uuid, domain_name, alias, parse, …)`; each profile has one domain row `all` (alias false; parse true only on `external-ipv6`) | `information_schema.columns` |
| Ports for A1 | 5090, 5091, 8443, 8782, 3478, 5349: **all free**. RTP range: FreeSWITCH default 16384–32768 (not set in `switch.conf.xml`) | `ss -ltnup`; `switch.conf.xml` |
| Park (valet) | per domain: `valet_park_auto` = **`park+*5900`** (next free slot), `valet_park` = **`park+*5901–*5999`** (slots); the lot is **`park@<domain>`**; a parked call is held by `valet_park park@${domain_name} *<slot>`; slot use is read with `valet_info park@<domain>` (empty `<lots/>` now). `valet_park_in`/`_out` (5900, 5901–5999 without `*`) are disabled | `v_dialplans`, `v_dialplan_details` (spike.vox.test), `fs_cli -x valet_info` |
| fail2ban | jails `fusionpbx`, `fusionpbx-mac`, `nginx-404`, `nginx-dos`, `ssh`, `sshd` | `fail2ban-client status` |
| **FusionPBX's event guard** | `event_guard.service` is active. On `sofia::register_failure` it blocks the source address in iptables chain `sip-auth-fail` (and `sip-auth-ip` on `pre_register`) **unless** the address is allowed by: a cached allow, a successful user log, an unblock, **an `allow` node of any access control**, or a current registration from it. The allow nodes are 10.10.0.80/32 (`providers`) and the RFC 1918 ranges (`rfc1918`); **127.0.0.1 is in none**. In `INPUT`, `-j sip-auth-fail` and `-j sip-auth-ip` come **before** `-i lo -j ACCEPT` (rules.v4 lines 22–25). **So a gateway on 127.0.0.1 that sends one wrong password before it holds any registration gets localhost blocked, and every gateway request to FreeSWITCH dropped.** P9 must prevent it: an allow node for 127.0.0.1/32 in an access control that **no profile applies** (never `providers`: that list skips authentication on `internal`), and a staging check that 127.0.0.1 is never in either chain | `event_guard_service.php` lines 119–157, 198–208, 333–420; `v_access_control_nodes`; `/etc/iptables/rules.v4` |
| Firewall anchors | rules.v4 INPUT line 20: `-s 10.10.0.80/32 … --dports 5432,8780` "PhotonVox from LXC 800"; line 21: `-s 10.2.1.5/32 -i wg-mgmt … 5432,8780` (production demo over mgmtnet); then the guard chains, `-i lo` accept, `RELATED,ESTABLISHED`, the scanner string drops, and accepts for 22, 80, 443, 7443, 5060:5091 (TCP+UDP), 16384:32768/udp, ICMP, 1194/udp. The runner's traffic arrives from **10.10.0.11** (py) | `/etc/iptables/rules.v4`; `SSH_CLIENT` |
| Opus and spike 2a's edits | `mod_opus` loaded; backups `vars.xml.bak-webrtc-20261211T191314Z`, `modules.conf.xml.bak-webrtc-20261211T191314Z` | `module_exists`; `ls` |
| Resources with the demo running | 2 cores, 2048 MB: 416 MB used, 1631 MB available. FreeSWITCH 116 MB, PostgreSQL 326 MB, php-fpm 97 MB, nginx 12 MB; load 0.2–0.5 | `free -m`, `ps`, `uptime` |

### 2f. L1 on staging: the first calls through the real gateway (2026-12-12)

**M1 reached** (`engine/staging/prove-apps.sh m1`, 9 of 9): a headless browser device paired by code connects to vox-gateway on CT 610 with
its device key (55 ms to ready) and calls the echo (answered in 279 ms; Opus, DTLS-SRTP, the tone back, 0 lost; ICE srflx to host); calls the
SIPp desk phone 201 (one INVITE, the app leg Opus over DTLS); and is called by it (rings, answer to 200 in 152 ms, the desk phone's tone heard
in the browser). vox-gateway uses 7.6 MB. staging-check.sh passes before and after.

**Installed on CT 610** (A1-PLAN §14 L1): the photonvox-a1-* firewall lines (with the coturn relay drop line), Opus, the `apps` profile
(started with `sofia profile apps start`, no FreeSWITCH restart), coturn (test certificate), vox-gateway 38494c2db258 (test certificate,
admin 10.10.0.60:8782 for LXC 800 only, devices 10.10.0.60:8443), vox-agent with the gateway-only secret (then 0.4.0 by the Step 4 session).
The dev stack on LXC 800 seeded `a1.vox.test` (seed-a1). strace and tcpdump were installed on CT 610 for the debugging (no-install-recommends).

**Found by running it for real, all fixed:**

| Found | Fix |
|---|---|
| **Connor's staging guard (`inet vox_guard`) drops TCP/UDP to ports 5060–5099 for any address outside 10/8, 172.16/12, 192.168/16, and 127.0.0.1 is outside them**: the gateway's connection to the apps profile on 127.0.0.1:5091 was silently dropped (520 drops counted). The guard itself is right and untouched | The apps profile moved to **127.0.0.1:5190 (SIP) and 5191 (WS)**; a test keeps both ports out of 5060–5099 |
| **Chrome refuses FreeSWITCH's WebRTC answer under `bundlePolicy: 'max-bundle'`**: the answer carries no `a=mid`, and with max-bundle the offer already establishes the BUNDLE group ("Answer cannot remove m= section with mid='0' from already-established BUNDLE group"). The same answer is accepted under `balanced` (proved in a bare RTCPeerConnection) | `@photonvox/calling`'s browser peer uses `bundlePolicy: 'balanced'` (one audio section: nothing changes on the wire). react-native-webrtc (A3) must do the same |
| FreeSWITCH advertised its LAN address (10.10.0.60:5090) in the apps profile's URL, Contact and Via: `ext-sip-ip` was cloned from internal | The apps render sets `ext-sip-ip` to 127.0.0.1 (media keeps `ext-rtp-ip`) |
| `webrtc.sh` looked for `,opus,` but FreeSWITCH 1.11.1 prints `codec,OPUS (STANDARD),mod_opus` | The check takes both forms; the fake engine prints the real one |
| CT 610's **/tmp was 755** (since the demo simulator's install on 2026-12-10: an archive of `.` extracted into /tmp), so apt and every non-root writer failed | /tmp back to 1777; demo-sim.sh extracts into its own temp folder; staging-check.sh fails on anything but 1777 |
| The harness page is fulfilled by Playwright with no real origin, so Chrome's Local Network Access check blocked its socket to the private 10.10.0.60 | The harness turns that check off (a real gateway has a public address, decision 21) |
| **Desk-phone calls from LXC 800's 10.10.0.80 are taken as the carrier's**: that address is in staging's `providers` list, which the internal profile applies, so the call skipped digest and met `UNALLOCATED_NUMBER` in the public context (SPIKES §1c's trap) | Desk phones' outgoing calls come from the demo's routed network (172.31.61.6); the answering phones stay on 10.10.0.80, as the demo's do (a routed Docker network lets a container's calls out but not an INVITE in) |
| prove-apps.sh's bare `wait` also waited for the serving devices, which never end; its "paired already" note was parsed as JSON | Each wait names its own call; the note goes to stderr |
| The gateway's FreeSWITCH supervisor never logs a failed ping, so the dropped connection was silent | Fixed in A1-PLAN P6b (2026-12-12): `fs_unreachable` (Warn) names FreeSWITCH's address, a reason (`refused`, `timeout`, `reset`, `lost` or `error`) and the failures so far, the first at once and then at most one a minute; `fs_connected` then says how many failed |
