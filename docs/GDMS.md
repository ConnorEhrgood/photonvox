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
| removal, dissociating the user | `POST sip/account/delete` {idList, orgId} | After a removal that changed the extension's password: the account PhotonVox created is deleted (section 9). `errorIdList`: `50025`; an empty list `31000`: both mean gone |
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
- `POST task/list` reports a finished reboot with **status 3**, a value the reference does not document. Read on 2026-12-17 (`{orgId, pageNum, pageSize}`; the reference's own description of the call is a
  copy of task/add's and does not match): `data.result[]` rows of `{id, taskType, status, startTime, endTime, orgId, name, creator}` (the task's id is `id` here, `taskId` in task/add's answer, per the reference), and the
  only task in the organization, a reboot of 2026-12-12, had `status` 3 and an `endTime` exactly five minutes after its `startTime`. Used since 2026-12-17 to follow a factory reset (section 9); samples in `contract/gdms/samples/task-*.json`.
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

### A converted phone is PhotonVox's own phone (2026-12-17, branch `hickory/normal-tenant`)

Connor, 2026-12-17: every phone on Hickory's list said "Changed only by Photon", and nobody on staff could change anything: "We need HUEPC to be a completely normal tenant". Why it was so: Hickory was
taken over in place, its phones were found in GDMS as they were (`adopted`), and PhotonVox holds none of their extensions' SIP passwords, so it cannot reset, re-key or remove one safely. The conversion above is
what changes that, one extension at a time, by the operator's command only. **What a successful `--apply` now does to the phone** (nothing runs on deploy or on migration; migration 0022 only adds a
nullable column):

- `Phone.adopted` becomes false **and `Phone.converted_at` is set**, in the one transaction that seals the new password (`convert._record_done`). That mark is the whole representation: no enrollment is invented and
  nothing is guessed from the password or the GDMS account. `--undo` clears it with the flag (only for the phones that conversion marked and that are still live: a removed phone stays removed, a phone enrolled later on the
  same MAC is never made adopted). A phone converted by earlier code carries no mark and is treated as before (not enrolled); none exists on production.
- `retire.enrolled()` is true for a converted phone, so **Remove asks GDMS for a factory reset, then deletes the device, writes a new random password for the extension (engine only) and deletes the GDMS account** (recorded
  `origin = created` by the conversion), exactly as for a phone PhotonVox added. Retry and Remove work in the web; there is no "Changed only by Photon" and no "Adopted" badge. The dialog adds that settings made on the
  phone by hand are lost.
- **The extension is no longer "original"**: `enroll.original_extension` is "a hand-built row the takeover bound **and** PhotonVox holds no password for it" (`engine_secret`, read as the system: the API's role has no
  grant on that table). So the removal's plan is `rotate`, not `original`; `account_not_ours` and `existing` still apply to an account GDMS had before (a converted extension's account is `created`; after `--undo` it is
  `existing` again, and the extension original again). Removing the phone **closes the conversion** (`phones.password_old_forgotten`, why `removal`): the table allows one live rotation per extension and the old password
  could never be put back over a newer one, so a later `--undo` says "nothing". A conversion that is not `done` stops the removal (`rotation_pending`; it cannot happen for a phone that is no longer adopted).
- **The user** of a converted extension may be removed on the Users page once nothing else holds them (no phone, nothing naming them, no voicemail messages, not a safety line). The dialog says the extension was hand-built and
  that PhotonVox cannot see hand-built rows elsewhere on the engine (a dial plan naming it). "Remove phone and user" is still only for users that phone's enrollment added (`created_user`).
- **Safety lines stay Photon's.** A safety phone (an HT-series adapter, or a user named elevator, alarm, fire, panic, life-safety) that was there before PhotonVox, adopted **or converted with `--elevator`**, is
  `locked: "safety"`: the page says "This phone is an analog adapter or carries a safety line (such as the elevator's emergency line), so it is changed only by Photon staff. Ask Photon." (an HT adapter used for a fax is
  covered by the same words, so they do not claim a safety line for every one), the web refuses Remove (409 `safety_line`; an adopted one keeps its code `adopted`), and the steps themselves never reset it or change its
  password (`leaving_refusal`). **The operator's `remove-phone` refuses it too unless `--elevator` is given** (the same flag `manage-phones` uses; `retire.safety_line` is the one rule both use); with it the device is deleted in
  GDMS and nothing else happens (no reset, no new password). A safety phone staff enrolled themselves through the add screen is theirs to remove, as before.
- Whatever is not converted behaves exactly as before: adopted, refused (409 `adopted`), the worker fails anything queued for it. Only the sentence changed: "This phone was set up before PhotonVox took over. Photon needs to take it
  over once before it can be changed here. Ask Photon." (the API, the worker and the page: the page's two sentences are read by `tests/unit/test_phone_rules.py`, which fails when they differ from `rules.py`'s).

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

- ~~Rotating the extension's password when only a phone is removed~~ and ~~a factory-reset task before the delete~~: built 2026-12-17 (section 9); the new password is kept out of GDMS and the user's account there is deleted instead (section 9, same day).
- Moving a phone to another user, model templates and per-phone XML, tasks other than reboot and factory reset (firmware upgrade), the phone-model table, the periodic full
  `device/list`, the push subscription in production: not built.
- How a factory-new GRP2602G finds GDMS (Grandstream's zero-touch redirect at first boot is expected; proven only with the real phone).
- Rate limits: not documented, not measured.

## 9. Removing a phone: its memory and the password it holds (2026-12-17)

A phone removed from PhotonVox still holds the extension's SIP password in its own memory. Connor's rule (2026-12-17): the guarantee is that **the password
it holds stops working**; the factory reset is best effort, and **the removal itself never waits on either**. App/phones/retire.py (a critical module) does
both; app/phones/enroll.py runs them as steps of the removal, each recorded and safe to run again.

**What a removal does to a phone PhotonVox enrolled** (no tick box, no option; the Remove dialog says it):

| step | what | result when it cannot |
|---|---|---|
| `reset_requested` | `task/add` {taskName, taskType **2**, macList, execType **1**, orgId}, asked **before** the device is deleted (while GDMS has it and it may be online). The task's id is recorded at once | GDMS refuses (30050...): `not_reset`, the removal goes on. GDMS unreachable: the removal is tried again like any step (the device's deletion needs GDMS too) |
| `reset_checked` | up to **45 s**, every 3 s, `task/list` for the task: status **3** means finished. An offline phone is looked at once (nothing can happen before it connects). The phone going offline or unsynchronized is noted (`went_offline`: a reset restarts it) but is only "requested", never "reset" | not finished: `requested`; a look that fails is not evidence either way |
| `device_deleted` | `device/delete`, as before | |
| `credential_done` | the password: see below | |
| `gdms_account_removed` | after a new password only: the user is dissociated from GDMS by deleting the SIP account PhotonVox made for the extension (`sip/account/delete`) and PhotonVox's record of it; see below | never blocks (below) |

**The password** (`rules.credential_plan`): when the enrollment created the user, the user's removal deletes the extension and the GDMS account, so the password dies with them
(`user_removed`). When the extension stays and **no other live phone uses it** (a phone that is itself being removed does not count), a new 24-character password is
written to the engine (the adapter's compare-and-set, the directory cache cleared: `convert._engine_to`), and the
extension's stored password is the new one (`rotated`). **The old password is the one PhotonVox holds** (`engine_secret`: every extension it created, a new user's, and every one the
operator converted), so nothing is read from the engine for it (2026-12-17: removing the phone on extension 207, a new user's, stopped with "PhotonVox cannot read this extension's password" because
the removal read it through `photonvox_extension_password` (engine/live/gate-ext-password.sql, H4), which was never applied on live-a). With the function installed the compare is the password itself, as before. Without it
(`passwords.NO_FUNCTION`: not installed, or not allowed) the write role cannot compare a password it cannot read (an `UPDATE ... WHERE password = x` needs SELECT on the column, which gate-1c withholds), so the change is
made only if the row shows nobody edited it since the rotation began (`passwords.change_untouched`: `update_user` empty and `update_date` empty or not older than the rotation's start; every FusionPBX edit stamps them and
PhotonVox's inserts do not). That is **weaker** than the compare: a direct SQL edit that leaves the stamps alone is not seen. It is also **blind to whose stamp it is**: PhotonVox's own earlier change to the row (a removal's new password,
a publish that renamed or re-ruled the extension) stamps `update_date` too, so **a second removal on the same extension, or a removal after such a publish, is refused without the function** with a sentence that names both causes, and the
one-time setup (H4) is what finishes it. A new user's first removal (`update_date` empty: PhotonVox's insert leaves it so; verified on live-a for extension 207) is not affected. An extension PhotonVox holds no password for is read through the function, and without it the removal says the engine needs a one-time setup by Photon.
**What a refusal leaves behind:** nothing. A refusal that wrote nothing (the password or the row was changed, the extension is not there: `convert._engine_to`'s `engine_changed`, `engine_edited`, `engine_missing`) drops the rotation's record (`retire._stopped`),
because a record that stays is read by the next try, and by the shared-extension rule, as "the engine already holds the new password": after a refusal, a second phone added for the same user would be called not shared and have its password changed under it,
and a retry would accept an edit stamped before the first try (the retry's allowance for the engine's clock, `SKEW_S`, is for a try whose predecessor may have written). Only a failure that does not say nothing was written (the cache clear after the write, the engine not answering) keeps the
record, marked `engine_tried`; the next try then finishes it, allowing 120 s for the engine's clock against its own earlier stamp. The sentences:
"Someone changed extension N's password in FusionPBX, so PhotonVox did not change it..." (the engine holds another password than PhotonVox's), "Extension N's record in FusionPBX was changed after PhotonVox set its password (by someone in FusionPBX, or by a change PhotonVox itself made...), and the
phone system's engine needs a one-time setup by Photon..." (no function, row stamped), "PhotonVox cannot find extension N on the phone system's engine (or it is not one PhotonVox manages)..." (deleted in FusionPBX, or in a domain not on the managed list; held password or not),
"PhotonVox holds no password for extension N, and the phone system's engine needs a one-time setup by Photon..." (neither the record nor the function). None of them is followed by "Remove it again to finish": they say what has to happen first (an add that needs the password says the same: `enroll.sip_password`). **The new password is not put into GDMS** (Connor, 2026-12-17: there is no reason to until a new phone is registered to the user). There is no phone to
wait for (it is leaving) and nothing to put back, so none of stage 2's registration wait, restore or undo applies; what it keeps is the order: the **device is deleted first** (so GDMS cannot push anything to the phone it is meant to lock out), then
the engine (this is what kills the credential). The new password is sealed in `password_rotation` (purpose `removal`) before the engine is written; a rotation that has begun is always finished by the next try, whoever else is on the
extension by then. If the engine cannot be read or changed, the removal stops ("Removal stopped", Remove again), because that is the guarantee. Passwords appear in no result, audit record, log or answer.

**The user is dissociated from the extension's GDMS account** (step `gdms_account_removed`, `retire.account`; Connor, 2026-12-17: the removed phone must not end up registered again). `device/account/configuration` has no known
"unassign" form (none is guessed), so after the device is deleted and the password changed, **the GDMS SIP account PhotonVox created for the extension (`gdms_sip_account.origin` `created`) is deleted** with `sip/account/delete`, and
PhotonVox's record of it with it. The next phone enrolled to that user then finds no account and creates a fresh one with the extension's then-current password (`enroll._account`, unchanged: this is where the new password reaches GDMS). Rules:
- It runs only after a rotation (`rotated`). A removal with the user already deletes the account in its own step (`account_deleted`), so nothing is deleted twice (`credential` `user_removed`: this step does nothing). A shared extension, one that was there before PhotonVox, an account GDMS had before
  PhotonVox (`existing`, `account_not_ours`), an adopted or not-enrolled phone, a phone with no extension: never rotated, and the account is never deleted.
- It never blocks the removal. GDMS unreachable, or its own service errors (50004, 50012, 13000, 40002, in the call or in the batch's answer for the account): tried again like any step, the engine is not changed again. `50025` and `31000` mean the account is already gone: done (the record is dropped).
  Any other refusal (a refusal whose message is words, not a code, is one too: never taken for a delete): the account and its record stay and the result says "Grandstream would not delete the extension's account, so it still holds the old password, which no longer works. Ask Photon to delete it." (`result.account` `kept`, with `gdms_code`; a warning is logged). The old password is dead in the engine
  either way. The next phone for the user edits that account to the new password (the recorded hash differs), which is the path of every changed password; **if Photon has deleted the account by hand as the card asks, GDMS answers `50025`/`31000` to that edit, and `enroll._account` drops the stale record and makes a new account** (an unreachable GDMS is not that answer: the record stays and the add is tried again).
- No record of an account (a lost record): PhotonVox deletes only what it recorded as made, so nothing is deleted, but GDMS is read: an account found for the extension is reported ("PhotonVox had lost its record of the extension's Grandstream account, so it did not delete it: it still holds the old password, which no longer works. Ask Photon to delete it.", `result.account` `unrecorded`), none found is `none` and adds nothing. The next phone's enrollment edits it (it holds the extension's password, so the account is its own), as before.
- Another live phone on the extension: **who else is on it is asked again right before the password changes** (a phone added during the reset wait, the publish or a retry makes the extension `shared`: the password is left alone and the result says so). A phone whose add finished in the instant between that look and the engine's write holds the old password in its account; the account step then finds it in use (`in_use`), keeps the account for it and **brings it up to the extension's password** (`enroll._account`: an edit only when the recorded hash differs; a refusal GDMS will not take back is recorded as `gdms_code` on the result, an unreachable GDMS is tried again). Not closed: a phone added after that edit is not affected (it reads the new password itself).
- A removal that stopped after the engine changed (or at the account step) and is pressed again takes over the outcome it recorded (`retire.inherit`: the steps `reset_requested`, `reset_checked`, `device_deleted` (GDMS is not asked to delete the device a second time) and, for a `rotated` password, `credential_done` with its `credential`), so a phone added in between does not turn it into `shared` ("reset it by hand" for a password that was in fact changed). The account step then runs as the first try would have.
- Known narrow window, not closed: a phone added for the user between the check for other phones and the deletion could find its account gone; its add then stops at the line step and its retry makes a new one.
- The card's plan (`removal` in `GET /phones`) is decided by the same function as the removal (`rules.with_account`): an account GDMS had before PhotonVox is `account_not_ours` ("the password is not changed and the account is not deleted"), and the Remove dialog promises an account deletion only when a record of one PhotonVox made exists (`removal.account` `delete`).
- Result sentences added to "Its password no longer works.": "Its Grandstream account was deleted; a new phone for this user gets a new one." (`deleted`), the `in_use`, `kept` and `unrecorded` sentences above; `none` adds nothing.

**What is never rotated or reset**, and the result says so in words:
- **an extension shared with other live phones** (`shared`; its GDMS account is not deleted either): rotating would interrupt them, and a call placed from the extension in that moment (911 included) would be refused. The result: "This extension is shared with N other
  phones, so its password was not changed. The removed phone may still hold the password. Reset it by hand." (or, when the reset was seen to finish: "The phone was reset, but it may have loaded its settings again before it was removed. Reset it by hand to be sure."). Nothing says GDMS will wipe the phone later: the device is deleted, and a finished reset is not taken as the end of it, because the device was still in GDMS with its line when the phone restarted (whether it can load the live settings again in that moment is open: see the rehearsal list). The reset is still asked for. **Known limit**: there is no "also change the password" button, because it cannot be made safe: the
  engine changes first and the other phones learn the new password only when GDMS pushes it to them, and what that takes is the unknown of section 4c. The last phone removed from an extension is the one that changes the password.
- **an extension that was there before PhotonVox managed the phone system** (`original`): never touched, a taken-over domain's hand-built extensions included, even after `manage-phones` made one PhotonVox's.
- **an account GDMS had before PhotonVox** (`account_not_ours`), **a phone with no extension** (`none`).
- **a phone PhotonVox did not enroll** (`adopted`, `not_enrolled`: it has no enrollment of kind "add" that reached the device step without finding the device already in GDMS (`enrollment.result.preexisting`), which is also true of a phone `manage-phones` took over, of an add that stopped before the device, and of a device GDMS had before PhotonVox came to add it; or a safety line, `safety_user`): not reset, password not changed. Hickory's six desk phones and the
  HT801 elevator adapter are adopted: their removal is refused outright (409 `adopted`), and the worker, `retire.ask` and `retire.credential` refuse them again. A phone is removed from GDMS without a reset only if it was never PhotonVox's to wipe.

**The words** (`rules.reset_words`, `rules.credential_words`; on the card, `enrollment.result`, and in `manage gdms remove-phone`'s answer): "The phone was reset." / "A reset was requested but the phone is offline; GDMS may apply it when the phone
reconnects." / "A reset was requested but GDMS has not confirmed that the phone finished it; the phone may still be restarting." / "The phone was not reset: <why>. It keeps its settings until someone resets it by hand."; and, apart, "Its password no longer works." /
"Its password no longer works: the user's extension was removed." / the shared sentence above / the other cases. A registration that already exists on the engine lasts until it expires (the cache entry is cleared; docs/ENGINE.md), so "no longer works" means the next
registration is refused, within the registration's own lifetime, which is the case for a phone that was removed and unplugged.

**The operator** (`python -m app.manage gdms remove-phone <org> <MAC> [--with-user] [--dry-run] [--reset-timeout <s>] [--no-reset]`): the same removal. `--no-reset` is the emergency escape (the reset is not asked for; the password still stops working); it is kept on the
enrollment, is not a parameter of the web API (a test sends it and sees it ignored), and a worker that finishes the removal honours it. `--reset-timeout` is 5-300 s.

### The first real observation (2026-12-17, extension 207)

Connor removed the phone he had enrolled for a new user on extension 207 (MAC EC74D76CE70E, online). The result of that removal shows `task/add` (type 2, immediate) **accepted** a reset (task id **21213744**), `phone_online` true, and
`task/list` said status **2** shortly after (inside the 45 s wait; never 3). The removal then deleted the device from GDMS and stopped at the credential step (the bug above). Read read-only on the same evening (`task/list`, `device/list`):

| task | type | status | startTime (UTC) | endTime (UTC) | name |
|---|---|---|---|---|---|
| 21213744 | 2 (factory reset) | **4** | 2026-12-17 22:04:11 | 22:09:11 | PhotonVox reset |
| 20782805 | 1 (reboot, made by hand in GDMS) | **3** | 2026-12-12 01:29:00 | 01:34:00 | reboot Youth Director - 103 after move |

Both windows are exactly five minutes (`endTime` is the window's end, not the moment a phone finished). The reset task read **4** at 22:29 UTC and still reads **4** at 22:58 UTC (re-read read-only). What the numbers appear to mean (inference, not documented):
**2** = dispatched and under way inside its window, not finished; **3** = finished (the reboot, read days later; the reboots in the organizations of the same GDMS login read 3 too); **4** = ended without GDMS recording a finish (failed, expired, or its device gone). (One type 3 task in another
organization reads 7: not understood, and not ours.) The phone's MAC is **not in GDMS** any more (the organization lists seven devices, all Hickory's desk phones; the device was deleted by the removal).

**Can the phone be seen anywhere?** Not now. GDMS does not list it, and its registration lives only in the engine's memory (not read: no engine command was run). The engine's call records show it **before** the reset: `v_xml_cdr` (read-only `select`) holds one call
on 207's `extension_uuid` made after the extension was created (21:59:32 UTC): outbound to an outside number, 22:02:23 to 22:02:32 UTC, `NORMAL_CLEARING`, 2 s billed. So the phone had registered as 207 and could call, 108 s before the reset task started (22:04:11). There is no call record for 207 after that
(which proves little: a wiped phone is silent too). Two older rows carry the same `extension_uuid` (03:43 and 03:44 UTC the same day, one outbound and one inbound): PhotonVox derives an extension's uuid from the domain and the number (`uuid5`), so they belong to an earlier extension 207 that was deleted before this one was made, and say
nothing about this phone. **Until Remove is pressed again (after the fix is deployed), extension 207's engine password is still the one the phone was given** (nothing has been deployed or applied), so a phone that was not actually wiped and is still plugged in could register as 207.

**What this proves:** GDMS takes a factory-reset task for an online phone and returns its id; the task moved to a running status (2) within seconds, which fits GDMS having handed it to the phone (the status is not documented, so this is the reading, not a proof); a task whose device was deleted inside its window did not end as 3.
**What it does not prove:**
- Whether the phone was wiped. Nobody looked at it, and GDMS no longer knows it. Status 2 is "under way", not "the phone restarted".
- **Offline reset (question 1): not touched at all.** The phone was online.
- **Delete cancels the task (question 2): suggestive only.** The task ended 4, not 3, after the device was deleted at about 45 s, which fits "the delete orphaned it" (GDMS never heard the phone finish), but equally fits "4 is what every reset ends as when read after its window",
  or the phone never confirming. A control separates them: an online phone reset with its device **kept**, `task/list` read after five minutes (3 or 4?).
- **Whether the 45 s wait can ever see 3.** If a task only reads 3 once its window has closed (the reboot's `endTime` is its window's end), `reset_checked` will never see "reset" in 45 s and every removal says "requested, not confirmed". That is safe (the password is the guarantee) but the
  card would always sound unsure; the control above also answers it (does an online phone's reset read 3 within a minute with the device kept?).

### What is unproven, and the rehearsal that settles it

Nobody has seen a real factory reset task yet; nothing in GDMS was written to learn this section. The fake GDMS (`tests/fake_gdms.py`) models the unknowns as switches, every combination is tested, and the flow is correct under all of them **because the credential does not depend on the reset**:

1. **Does GDMS apply a reset to a phone that was offline when it was asked, when the phone connects?** (Connor's suspicion: it resets "the instant GDMS sees it".) Switch `apply_pending_on_connect`. The one real task seen had a window of five minutes between `startTime` and `endTime`, which suggests an instant task is not kept forever; if so a phone plugged in later than that is not reset.
2. **Does deleting the device from GDMS cancel a task still waiting for it?** Switch `delete_cancels_pending`. PhotonVox deletes the device right after asking (and after a bounded wait), so a pending reset might never reach an offline phone; the password is changed regardless.
3. **How long does an online phone take, and when does `task/list` say 3?** `reset_latency_s` (5 s in the fake); the wait is 45 s. Whether status 3 comes before or after the phone goes offline is not known, which is why the phone going offline alone is only "requested".
4. The task statuses other than 3 (the fake's 0 waiting, 1 running, 4 failed or expired are its own); whether task/add's answer carries `taskId` as the reference says (without it the task cannot be followed: the result is "requested").
5. What a reset phone does if its device is still in GDMS when it boots (it may fetch its accounts again: the reason the device is deleted after the reset and the password is changed), and what it does when GDMS no longer has it.

6. **What GDMS does when a SIP account that a device holds on line 1 is deleted** (`sip/account/delete`). PhotonVox deletes the device first, so the account has no device by then in a normal removal; a removal that retries, or a device GDMS did not delete, may find one. The fake empties the device's line; the real answer (refused as in use, or the line emptied) is not known, and a refusal is handled (`kept`).
7. Whether deleting the account makes a phone still holding it stop registering at once (it should not matter: the engine already refuses the old password).

**The first things to test on the next real rehearsal** (a spare phone, a throwaway user; Connor present; GDMS writes are the point of it). Read each task with `~/keys/gdms-tools/gdms.py` (`POST task/list`, read only) and the card's result sentences; keep the times.
- **A. online.** Add a phone for a new user, plug it in until "Registered", then Remove it. Expect "The phone was reset." Note: seconds until `task/list` shows the task with status 3; whether the phone's screen shows its factory setup; the task's `startTime` and `endTime`. The same removal's password: the old phone, put back on the network, is refused by the engine (its registration fails) and shows no account.
- **B. offline, device deleted** (what a real removal of an unplugged phone does): add a phone, wait for "Registered", **unplug it**, wait until GDMS shows it offline, Remove it (the card says "A reset was requested but the phone is offline"). Then plug it back in **within the five minutes**, and look: is it wiped (setup screen, no account)? Repeat with a second phone and plug it back in **after ten minutes**. This answers questions 1 and 2 together; if it was wiped, the task survived the delete and was applied on connect.
- **C. offline, device kept** (question 1 alone): with a third phone, unplug it and create the reset task by hand in GDMS (Tasks, Factory reset) **without** deleting the device; plug it back in within five minutes and look. If B was not wiped and C was, deleting the device cancels the task (2); if neither, an offline phone is not reset on connect (1).
- **D. the password and the account.** After A and B, confirm that the extension's password changed (the Phones page and `fs_cli` show the old phone failing to register) and that an extension shared by two phones was left alone (the other phone never dropped its registration, and its account is still in GDMS).
- **E. the dissociation** (2026-12-17). After Remove, check **in GDMS that the SIP account for the extension is gone** (Accounts: no entry for the extension on the PhotonVox server) and that the removal's card says "Its Grandstream account was deleted"; check the extension's engine password changed (`photonvox_extension_password`, or the old phone failing to register). Then **add a new phone to the same user**: PhotonVox must create the account again (a new id) with the new password, the phone must come online and register, and the card must show "Registered". Try also a refusal if one can be provoked (a device still holding the account): the result should say the old password is still in the account, and the next add should edit it. If Photon then deletes that account by hand, the next add must make a new one (the edit finds none, the stale record is dropped).
Write what was seen in the BUILD-LOG, and turn the three answers into the fake's defaults (`apply_pending_on_connect`, `delete_cancels_pending`) and, if the reset can be relied on, into a better word than "may" in the sentence a person reads.

**One run at a time, and what stays visible** (review fixes, 2026-12-17). A removal waits for the reset for up to 45 s (the operator's up to 300 s), so `enroll.run_one` claims the enrollment before any step: it moves `next_try_at` out by a lease (10 minutes for a removal, 2 for an add) in one conditional update, and a run that did not win the claim does nothing (the API's background task, the worker's tick and the operator's loop all come through it). A run that died leaves the lease to run out and the worker goes on. `_fail` never moves a phone that is already `removed`. The DELETE and retry routes lock the phone's row while they decide, so a double click is one removal. `GET /phones/removed` lists the last day's removals with their results, which the Phones page shows until each is dismissed (kept in the browser), so "reset it by hand" does not depend on the page that asked for the removal.
