# PhotonVox and Grandstream GDMS

What GDMS's API does as PhotonVox uses it, from Grandstream's reference (`https://doc.grandstream.dev/GDMS-API/EN/`: an apiDoc site; its data
file `api_data.js`, 64 entries, API v1.0.0 of 2019-10-18 and v1.1.0 of 2020-12-05, was downloaded on 2026-12-12 and parsed as JSON, never
executed) and from what was checked against the real API. The design is ARCHITECTURE §12 and §13; the code is `api/app/gdms/` (the only code
that knows GDMS) and `api/app/phones/`; request and answer samples are pinned in `contract/gdms/samples/` (each says whether it came from the
reference or from the real API).

**What was verified on the real API (2026-12-12, read only, nothing created or changed):** the token, `org/list`, `site/list`, `device/list` and
`sip/server/list`, first by the operator and then by PhotonVox's own client (`api/scripts/gdms_check.py`), so the client's token call and its
signatures are proven. **Everything that writes to GDMS (sites, SIP servers, SIP accounts, devices, line assignment, push) has been tested only
against the fake GDMS** (`api/tests/fake_gdms.py`), which follows the reference. The first real write waits for Connor's go.

## 1. Address, organization, token

| | |
|---|---|
| Host | `https://www.gdms.cloud` (US accounts; `eu.gdms.cloud` for EU). Calls go to `https://<host>/oapi/v1.0.0/<path>`; the token to `https://<host>/oapi/oauth/token`. Verified. (The reference's signature example also shows `api.gdms.cloud`: not used.) |
| Token | `GET /oapi/oauth/token?grant_type=password&username=…&password=<sha256(md5(password))>&client_id=…&client_secret=…` (lowercase hex, md5 first). The answer: `access_token`, `refresh_token`, `expires_in`, `scope` "read write". **`expires_in` was 86399: a token lasts about 24 hours** (the reference's samples show 3599 and 10716). Refresh: `grant_type=refresh_token&refresh_token=…` with the client id and secret. PhotonVox renews two minutes before the end, falls back to a fresh login if a refresh is refused, and logs in again once if a call answers 401 |
| Organization | First check (2026-12-12, morning): Photon's account saw one organization, "PhotonVox", id 196883, not its default (`isDefault` 0). **Later the same day it saw three:** "Hickory United EPC" (177316, HUEPC's own, which its phones were moved out of), "PhotonVox" (196883) and **"PhotonVox staging" (196886)**, none default. The API user has **no default organization**, so every organization's call must carry `orgId` **in its JSON body** (also on GET): with `orgId` as a query parameter `site/list` answered `14007` "account not bind default organization"; with it in the body it answered. PhotonVox's client puts `orgId` in the body of every call but `org/list` and the push settings. `manage gdms set` takes the only organization the account sees when the key file has no `GDMS_ORG_ID`, and **refuses when it sees several** (it does now: production's key file needs `GDMS_ORG_ID=196883`) |
| GET with a body | `org/list` and `site/list` are GET requests with a JSON body (`{"pageSize":30,"pageNum":1}`, `{"orgId":196883}`). Verified |
| What "PhotonVox" (196883) holds | Morning: one site, "Default" (836346), no devices, no SIP servers. After the operator's hand move of HUEPC's phones (Connor's go, 2026-12-12): sites "Photon" (836355) and under it "Hickory United EPC" (836356); SIP server 1251969 "HUEPC" (`huepc.pbx-pa.photoninfra.xyz`, UDP, 10 accounts: 100–108 and 701, passwords copied from the live engine); at the last read-only look 4 GRP2602 phones in 836356, each online with line 1 Up on its extension (101, 102, 103, 104); the other desk phones and the elevator's HT801 (701) follow. GDMS reports the model as **`GRP2602`** (not GRP2602G) |

**Can the API create a GDMS organization per customer? No.** The public reference (64 entries, v1.0.0 and v1.1.0) has only *List Organization*
(`GET org/list`) under Organization Interfaces. Channel Management's *Assign Devices to organization* (`POST channel/config`) takes an existing
`orgId` with a `siteId` and `macs`; it does not create an organization. The other channel calls (`channel/device/list`, `channel/sub/list`,
`channel/assign` to a subordinate channel, `channel/recycle`, `channel/remand`) create nothing either. Decision 11 stands: one GDMS organization
per environment, made by hand, with sites nested organization → site inside it.

## 2. Signing

Every call but the token's carries `access_token`, `timestamp` (milliseconds) and `signature` in the query string. The signature is the lowercase
hex SHA-256 of

    "&" + every query parameter plus client_id and client_secret, sorted by name, as name=value joined by "&" + "&"
    + (for a request with a body) the body's own lowercase hex SHA-256 + "&"

e.g. `sha256("&access_token=…&client_id=…&client_secret=…&timestamp=…&" + sha256(body) + "&")`. `client_id` and `client_secret` are hashed,
never sent. The body is hashed exactly as sent (PhotonVox sends compact JSON). `timestamp` must be close to GDMS's clock (`40002` otherwise;
the fake allows five minutes). Code: `api/app/gdms/signing.py` (100% branch coverage); the fake GDMS checks with the same function.
**Verified** on the real API for calls with a body (GET and POST). The reference's own sample signature (`c6c61b44…`) could not be reproduced
from its sample inputs under any reading tried; the real API, not the sample, is the authority.

## 3. Credentials (ARCHITECTURE §12: encrypted, never logged)

- The key file is `~/keys/gdms.env` on the runner (mode 600): `GDMS_HOST`, `GDMS_CLIENT_ID`, `GDMS_CLIENT_SECRET`, `GDMS_USERNAME`,
  `GDMS_PASSWORD`, optionally `GDMS_ORG_ID`, `GDMS_ROOT_SITE_ID`, `GDMS_API_VERSION`. Anything that reads it prints only which names are present
  and their lengths (`credentials.describe`).
- `python -m app.manage gdms set < key-file` (in the API container) stores them in `gdms_connection`: the client secret sealed with
  `SECRETS_KEY`; **the password never**, only sha256(md5(password)) (what the token call sends), sealed too. The table has no policy for the API's
  role; only the system reads it. `/platform/gdms` shows staff whether it is connected and answering, never a credential.
- httpx's own request log is turned down to warnings: its INFO line would print the URL, and the access token rides in it.
- `gdms check` (read only), `gdms push <https origin>` (a change in GDMS), `gdms off`.

## 4. The calls PhotonVox makes (enrollment, ARCHITECTURE §13)

| Step | Call | Notes |
|---|---|---|
| site | `POST site/add` {siteName, parentId, applyParentSiteConfig false, siteDesc, orgId} → `{id}` | One node per organization (under `GDMS_ROOT_SITE_ID`, or top level), one per site under it. `20008` (a sibling of that name exists): found again through `GET site/list` |
| server | `POST sip/server/list`, else `POST sip/server/add` {serverName, sipServer = the phone system's SIP domain, outboundProxy, sipTransport "0"/"1"/"2" (UDP/TCP/TLS), source 1, orgId} | Outbound proxy and transport from the instance's `sip_access` (`manage set-sip-access`). With an outbound proxy the SIP domain need not resolve in DNS |
| account | `POST sip/account/add/single` {sipServerId, sipUserId = sipAuthenticationId = the extension, sipAuthenticationPassword, displayName, accountName, voiceMailAccessNumber `*97`, orgId} → `{id}`; `POST sip/account/edit` when the password or name changed | The password is the one PhotonVox's adapter gave the extension (`engine_secret`, sealed); PhotonVox keeps only its SHA-256 beside the GDMS id to notice a change. `31004` (exists): found through `sip/account/list` and edited |
| device | `POST device/add` [{mac, sn, siteId, deviceName, orgId}] (a list, up to 100) | A device's refusal comes **inside a successful answer** (`retCode` 0, `errorDeviceList[].errorMsg`). `30007` (MAC exists) when `device/list` finds it in Photon's organization counts as done (an earlier try) |
| line | `POST device/account/configuration` {mac, sipAccountDeviceList [{sipAccountId, accountIndex 1}], orgId} | `31018` (already assigned) counts as done; `31019` (line 1 holds another account) is said plainly |
| line status | `POST device/account/status` {mac, orgId} → `sipAccountInfoList[]` {account (the line), sipUserId, serverName, sipServer, accountStatus "Up"/"Disabled"/"exception", callStatus} | Verified on the real API for HUEPC's moved phones (the shape PhotonVox's adoption matches on) |
| status | `POST device/list` {mac, pageNum, pageSize, orgId} | `status` 1 online / 0 offline / -1 abnormal; `accountStatus`; `deviceType` (the model); firmware; public IP (the private one is not kept) |
| removal | `POST device/delete` {macList, orgId} | The answer's `errorMacList`: `30000`/`30014`/`50025` (no such device) counts as gone |
| push | `POST callback/set_url` {callbackUrl}; `POST subscribe/save` {device: {voip: {orgType 1, subscrList [{orgId, contents ["deviceStatus", "accountStatus"]}]}}} | §5 |

GDMS's refusals as the integrator reads them (`api/app/gdms/errors.py`): **30010** "The serial number does not match this MAC", **30011** "This
phone belongs to another company's GDMS account: ask the seller to release it", **30012** "Grandstream's device management does not support this
model", 30004, 30007, 50007, 31019; 40002, 50004, 50012 and 13000 are retried; anything else is "GDMS refused the change (Photon has been told)".
Each step is recorded when done (`enrollment.steps`) and what GDMS holds is recorded at once (`gdms_site`, `gdms_sip_server`,
`gdms_sip_account`), so a retry continues where it stopped. A call that may pass is tried three times in a few seconds; the enrollment then
retries with backoff (10 s doubling, at most 10 minutes) up to 8 times.

### Other calls checked by the operator (2026-12-12, not used by PhotonVox yet)

- `POST device/detail` {mac, isFirst "1"} answers the device's `rebootTime` (in local time) and its network fields (the reference: only while
  the device is online; later reads carry `isFirst` "0" for up to a minute).
- `POST task/list` reports a finished reboot with **status 3**, a value the reference does not document.
- `sip/account/info` returns `sipAuthenticationPassword` null: **GDMS never returns a password**, so PhotonVox cannot learn one from it.

## 4a. Adopting phones already in GDMS (HUEPC)

Connor asked (2026-12-12) that HUEPC's existing phones show in PhotonVox. With his go the operator moved them by hand from HUEPC's own GDMS
organization into "PhotonVox" (sites Photon → Hickory United EPC, the SIP server "HUEPC", accounts 100–108 and 701 with the engine's passwords).
`python -m app.manage gdms adopt <organization id> <GDMS site id> <directory site id>` (`api/app/phones/adopt.py`) then records them, **read only
toward GDMS** (`site/list`, `device/list`, `device/account/status`): every device in that GDMS site and the sites under it becomes a phone of the
organization at the directory site, **adopted**; its user is the one whose extension is the SIP user on line 1, when line 1 is on the phone
system's own SIP domain. What does not match (line 1 empty, on another server, an extension the published document does not have, a MAC
PhotonVox already added) is listed, not recorded; run again, it updates and lists what left GDMS; it never deletes. An adopted phone's status is
read like any other's (GDMS's status, the engine's registration). **Nothing is pushed to an adopted phone:** no template, XML, account change,
reboot or removal; the routes refuse removing or retrying one (409 `adopted`), and the worker fails any step queued for one without touching it.
Verified: the line 1 shape on the real API (read only, 4 phones); the adoption itself only against the fake GDMS and a copy of the rules, since
PhotonVox's production database (HUEPC's published document) was not read.

## 4b. Phones on a phone system taken over in place (Hickory; decision 35, 2026-12-13)

Until 2026-12-13 every phone was refused on a taken-over phone system ("adopted"): PhotonVox holds none of the hand-built extensions' SIP
passwords, so the account step could not run. That refusal protected three things; each is now a rule of its own:

| What the refusal protected | The rule now | Where |
|---|---|---|
| No extension's SIP password is invented or changed by an enrollment | A **new user's** extension is created by a publish, so the adapter generated its password (sealed in `engine_secret`, as for every extension PhotonVox builds). For an **existing user** the extension's GDMS account is **found** by SIP user id on the phone system's SIP server (`sip/account/list`) and **reused as it is** (recorded `origin = existing`, no password hash: GDMS never says a password): no `sip/account/edit`, no `delete`, no second account. Only when GDMS has none is one **created**, with the password the engine holds: read through `photonvox_extension_password(domain, extension)` (engine/live/gate-ext-password.sql: one extension at a time, managed domains only, EXECUTE for `photonvox_rw` alone; the column itself stays unreadable), sent to GDMS, and kept nowhere (only a keyed hash of it, HMAC-SHA256 under a key derived from `SECRETS_KEY`, beside the account's id: a hand-chosen password must not be guessable from an unkeyed one). Without the function (not applied yet) that one case says so plainly ("PhotonVox cannot read this extension's SIP password…") and nothing else is affected | `phones/enroll.py` `_account`, `engine/passwords.py` |
| Nothing is pushed to a phone that was in GDMS before PhotonVox | A phone's own `adopted` flag: its enrollment steps, retry and removal are refused by the routes and by the worker, whatever else is true of the phone system | `routes/phones.py`, `enroll.run_one` |
| A removal never takes what was there before | A removal may take the user with the phone only when **that phone's enrollment added the user** (`phone.created_user`), **no other live phone** uses them, **the extension is not one the takeover bound to a hand-built row** (`enroll.original_extension`: its adoption id is not the one the builder derives), and the document without them still compiles (no ring group, menu, number or page names them). Checked when the request is made and again when the step runs | `phones/rules.py` `removal_refusal`, `enroll._remove` |

A phone added at a site that holds adopted phones joins **their GDMS site** (the organization's node `gdms adopt` recorded as "adopted"): no
second site beside it. The SIP server is the one that is there (found by the domain's name, as before).

**Removal, step by step** (each recorded in `enrollment.steps` when done, each safe to run again): `device_deleted` (`device/delete`; already
gone counts as done); for a user the phone brought: `user_unpublished` (a version without the user is queued once and waited for: the writer
removes what the last publish wrote and this one does not, so the extension row and its voicemail box leave the engine and `directory.<ext>@<domain>`
is cleared; refused while another publish is queued or running, and when the box holds voicemail messages, which the adapter cannot remove),
`account_deleted` (`sip/account/delete` of the account **this enrollment created**; one GDMS already had is never deleted; no record means nothing to
delete), `records` (the stored password and PIN, the account's record). A failure part way leaves the phone `ready` with "Removal stopped: … Remove
it again to finish": the next try finds what is already done. **Removing only the phone** (the second phone of an existing user, or "Remove" without
the user) deletes the device and nothing else: the user, their extension and the GDMS account stay, and the extension's password is still the
other phone's. (Rotating the password when only a phone goes is the old deferred item below.)

A **second phone on an extension** cannot be told from the first by the engine's registrations (they name the extension and the make). Such a phone
counts as registered when GDMS also says its own line 1 is `Up` (`device/account/status`).

**Unproven against the real GDMS** (everything here ran against the fake and, for the engine side, a scratch engine): that GDMS accepts one SIP
account on the lines of two devices (the reference's error 31018 says "the same device repeatedly", which suggests it does; if it refuses, the card
fails with GDMS's own words and nothing else was touched); that `sip/account/delete` behaves as the reference says; and whether deleting a device
leaves its account assigned anywhere (the account is deleted by id either way).

### The voicemail code on a new account (2026-12-16)

A SIP account PhotonVox creates (a new user's, or an existing user's whose GDMS account was missing) is sent with `voiceMailAccessNumber` `*97`
(`VOICEMAIL_ACCESS_NUMBER` in `app/gdms/client.py`). The reference documents the field on `sip/account/add/single` v1.0.0 (an optional string)
and on `sip/account/add` and `sip/account/edit` v1.1.0, so the one add call carries it; no edit follows. Without it a phone shows "configure
voicemail" on its voicemail key, as Hickory's Main Office did on 2026-12-14. On the FusionPBX engine `*97` checks the caller's own box with its PIN
(dial plan `vmain_user`); `*98` is the main voicemail menu. **GDMS cannot read it back:** `sip/account/info` (v1.0.0 and v1.1.0) and `sip/account/list`
do not return the field (checked read-only on the real API, 2026-12-16), so PhotonVox cannot tell whether an account has it. An account GDMS
already had (adopted, or found for a hand-built extension) is not edited here. If a phone still asks to configure voicemail, set the account's
voicemail access number to `*97` through `sip/account/edit` v1.1.0, sending every field of the account (as was done by hand for Hickory's six, with the operator's
`set_vm.py <extension>`); a partial edit is not proven safe. Not proven: whether PhotonVox's own `sip/account/edit` (v1.0.0, which does
not document the field) keeps a number set at creation; the first real password change on a created account will show it.

## 4c. Taking over a hand-built extension's password (stage 2; decision 35, 2026-12-13)

`manage gdms manage-phones` (docs/ENGINE.md, "Hickory fully managed", stage 2) makes one adopted extension PhotonVox's. The GDMS calls it uses, all against the fake so far:
`sip/account/list` (the account of that extension on the phone system's server: its id and its names), `sip/account/edit` (the id, the server, the SIP user id, **the new password**, and the account's own
`displayName` and `accountName` kept as found, so a hand-made name is not renamed), `device/list` (`status` online, `isSynchronized`), `device/account/status` (line 1 `Up`), and, only with `--reboot`, once,
`task/add` (type 1, immediate: reboots that one phone). **Nothing else is written, and nothing is ever read back from GDMS: it never returns a password**, so PhotonVox holds the password in its own sealed
record (`password_rotation`, then `engine_secret`) and compares nothing with GDMS but the phone's behavior.

Not documented by the reference and so **not assumed**: when an edit reaches the phone (at once, or at its next provisioning check), whether the phone then re-registers by itself, whether
`isSynchronized` goes to 0 and back, and whether `sip/account/edit` leaves the fields PhotonVox does not send (a voicemail access number, a second server) as they were. The command verifies instead
(online, synchronized, line Up, a fresh registration on the engine) and restores the old password when it cannot; the first real extension is the first real answer to each. After a conversion the account
is recorded `origin = created` with the hash of the new password, so a later enrollment on that extension finds it ours and changes nothing.

## 5. Push, then pull

The reference shows the callback unsigned (`{"messages": [{type 1, mac, statusType 0, deviceStatus} | {type 1, mac, statusType 1,
accountIndex, userId, accountStatus} | {type 2, alertType, …}]}`). PhotonVox treats it as a notice only: its address carries a random token
(`/integrations/gdms/v1/notify/<token>`, the token kept as a SHA-256, a new one each `gdms push` or `gdms set`), a wrong token is "not found",
the body is capped at 256 KB, and the only thing taken from it is the MACs, whose status is then read from `device/list` on the worker's next
pass. Without a push (not yet subscribed in production) the worker reads each new phone every 20 seconds for its first hour, then every 5 minutes.

## 6. The engine side of the card

"Registered" is the engine's, not GDMS's: vox-agent's `live` lists the domain's registrations, and the phone counts as registered when its
extension is registered by a User-Agent naming Grandstream (an app or a softphone on the same extension does not count). On the live engine
this needs the new domain in `VOX_AGENT_DOMAINS` (docs/DEPLOY.md).

## 7. Labels and MACs

Grandstream's MAC prefixes in the IEEE registry (MA-L, read 2026-12-12): **00-0B-82, 14-4C-FF, C0-74-AD, EC-74-D7**; none in MA-M or MA-S. PhotonVox
warns, never refuses, when a MAC has another prefix.

**Serials do not end with the MAC's last six digits.** The reference's examples (16-character serials such as 20EYZK0JA0ED16CF for MAC
00:0B:82:ED:16:CF, and a 17-character one for error 30010) suggested they do; real devices say otherwise. Seen 2026-12-17: the GRP2602G box
label (S/N 34C04Y06FC, MAC EC74D76CE70E) and the seven devices in Hickory's GDMS account, read with `device/list` (34C04YF9B4 / EC:74:D7:6C:E5:84,
34C04Y7D16 / EC:74:D7:6C:E5:A0, 34702F8407 / EC:74:D7:40:05:BC on an HT801V2, 357089F977 / EC:74:D7:B1:0B:4A on a GRP2650, and others): all 10 letters and
digits, none related to its MAC. PhotonVox therefore checks a serial's shape only (8-24 letters and digits) and never compares it with the MAC; an earlier
warning that said so was false on every real phone and was removed (web and API). Whether GDMS's 30010 compares anything is not known: it is shown as it comes.

**The real box label** (Connor's photo, 2026-12-17), read by eye: "GRANDSTREAM", the model "GRP2602G" (text only), "S/N 34C04Y06FC" with a Code 128-looking
barcode above it, "MAC EC74D76CE70E" with a Code 128-looking barcode above it, "P/N 962-00146-12A" (text only) and a large EAN-13 at the bottom
(6947273704133, the retail barcode). The barcodes are assumed to carry the bare values; the scanner also reads prefixed ones ("MAC:", "S/N:"), Code 39,
QR, Data Matrix and UPC-A, and a QR code holding several fields. The EAN-13 and any all-digit barcode are ignored (never a serial; from the camera an unlabelled 12-digit
decimal is a UPC-A, not a MAC; typed or pasted it is taken as a MAC, with the non-Grandstream warning). A text holding "MAC SN" separated by a space is read as two fields.
A label word ("S/N", "P/N", "MAC", "Model") counts only with a colon, "=", "#" or a space after it, so a serial that starts with "SN" is still a serial. What the camera actually decodes from the real label is not yet proven (the headless test draws it). `web/src/phones/label.ts`
is the one place to tighten.

## 8. Not done, or not known

- **Rotating the extension's password when only a phone is removed (decision 13) is deferred.** A user removed with their phone loses the
  password with the extension (it dies with the row), but a phone removed alone keeps a working password in its own memory until it is factory
  reset (a factory-reset task before the delete is the planned mitigation; also not built). Since 2026-12-13 PhotonVox can change a hand-built
  extension's password in a controlled way (§4c), which a later rotation-on-removal can reuse.
- Moving a phone to another user, model templates and per-phone XML, tasks (reboot, factory reset), the phone-model table, the periodic full
  `device/list`, the push subscription in production: not built.
- How a factory-new GRP2602G finds GDMS (Grandstream's zero-touch redirect at first boot is expected; proven only with the real phone).
- Rate limits: not documented, not measured.
