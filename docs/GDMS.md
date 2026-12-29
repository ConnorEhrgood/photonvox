# PhotonVox and Grandstream GDMS

What GDMS's API does as PhotonVox uses it, from Grandstream's reference (`https://doc.grandstream.dev/GDMS-API/EN/`: an apiDoc site; its data
file `api_data.js`, 64 entries, API v1.0.0 of 2019-10-18 and v1.1.0 of 2020-12-05, was downloaded on 2026-12-12 and parsed as JSON, never
executed) and from what was checked against the real API. The design is ARCHITECTURE §12 and §13; the code is `api/app/gdms/` (the only code
that knows GDMS) and `api/app/phones/`; request and answer samples are pinned in `contract/gdms/samples/` (each says whether it came from the
reference or from the real API).

**What was verified on the real API (2026-12-12, read only, nothing created or changed):** the token, `org/list`, `site/list`, `device/list` and
`sip/server/list`, first by the operator and then by PhotonVox's own client (`api/scripts/gdms_check.py`), so the client's token call and its
signatures are proven. **Everything that writes to GDMS (sites, SIP servers, SIP accounts, devices, line assignment, push) has been tested only
against the fake GDMS** (`api/tests/fake_gdms.py`), which follows the reference. The first real write waits for Connor's go. (Since then Connor has proven writes by hand; the one PhotonVox's own code makes for paging speakers, section 10, was proven by hand on 2026-12-21.)

## 1. Address, organization, token

| | |
|---|---|
| Host | `https://www.gdms.cloud` (US accounts; `eu.gdms.cloud` for EU). Calls go to `https://<host>/oapi/v1.0.0/<path>`; the token to `https://<host>/oapi/oauth/token`. Verified. (The reference's signature example also shows `api.gdms.cloud`: not used.) |
| Token | `GET /oapi/oauth/token?grant_type=password&username=…&password=<sha256(md5(password))>&client_id=…&client_secret=…` (lowercase hex, md5 first). The answer: `access_token`, `refresh_token`, `expires_in`, `scope` "read write". **`expires_in` was 86399: a token lasts about 24 hours** (the reference's samples show 3599 and 10716). Refresh: `grant_type=refresh_token&refresh_token=…` with the client id and secret. PhotonVox renews two minutes before the end, falls back to a fresh login if a refresh is refused, and logs in again once if a call answers 401 |
| Organization | First check (2026-12-12, morning): Photon's account saw one organization, "PhotonVox", id 196883, not its default (`isDefault` 0). **Later the same day it saw three:** "Hickory United EPC" (177316, HUEPC's own, which its phones were moved out of), "PhotonVox" (196883) and **"PhotonVox staging" (196886)**, none default. The API user has **no default organization**, so every organization's call must carry `orgId` **in its JSON body** (also on GET): with `orgId` as a query parameter `site/list` answered `14007` "account not bind default organization"; with it in the body it answered. PhotonVox's client puts `orgId` in the body of every call but `org/list` and the push settings. `manage gdms set` takes the only organization the account sees when the key file has no `GDMS_ORG_ID`, and **refuses when it sees several** (it does now: production's key file needs `GDMS_ORG_ID=196883`) |
| GET with a body | `org/list` and `site/list` are GET requests with a JSON body (`{"pageSize":30,"pageNum":1}`, `{"orgId":196883}`). Verified |
| What "PhotonVox" (196883) holds | Morning: one site, "Default" (836346), no devices, no SIP servers. After the operator's hand move of HUEPC's phones (2026-12-12): sites "Photon" (836355) and under it "Hickory United EPC" (836356); SIP server 1251969 "HUEPC" (`huepc.pbx-pa.photoninfra.xyz`, UDP, 10 accounts: 100–108 and 701, passwords copied from the live engine); at the last read-only look 4 GRP2602 phones in 836356, each online with line 1 Up on its extension (101, 102, 103, 104); the other desk phones and the elevator's HT801 (701) follow. GDMS reports the model as **`GRP2602`** (not GRP2602G) |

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
**Verified** on the real API for calls with a body (GET and POST). A request with a **form** (a multipart upload: `device/config/xml`, section 10) is signed
without the body's hash: each text field of the form is one more parameter beside the query's, and each file field is one more whose value is the lowercase
hex MD5 of the file's bytes (the reference's "Signature Calculation 2"): `sha256("&access_token=…&applyConfig=true&client_id=…&client_secret=…&mac=…&orgId=…&timestamp=…&xml=<md5 of the file>&")`.
`signing.sign_form` / `verify_form`; the URL still carries only `access_token`, `timestamp` and `signature`. The reference's own sample signature (`c6c61b44…`) could not be reproduced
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
| device | `POST device/add` [{mac, sn, siteId, deviceName, orgId}] (a list, up to 100) | A device's refusal comes **inside a successful answer** (`retCode` 0, `errorDeviceList[].errorMsg`). `30007` (MAC exists) when `device/list` finds it in Photon's organization counts as done (an earlier try). When PhotonVox did not put it there itself, only with the serial number GDMS has and from no other organization's site, else the add stops with `in_gdms` and staff are told (December audit VOX-A-6) |
| line | `POST device/account/configuration` {mac, sipAccountDeviceList [{sipAccountId, accountIndex 1}], orgId} | `31018` (already assigned) counts as done; `31019` (line 1 holds another account) is said plainly |
| line cleared | `POST device/account/configuration` {mac, sipAccountDeviceList [{**sipAccountId null**, accountIndex 1}], orgId} (`GdmsClient.unassign_line`) | **Verified on the real GDMS and a real phone, 2026-12-21** (section 9): accepted (retCode 0), `device/account/status` then lists nothing, and the **account itself is not deleted** (it only detaches from this device). **The empty list `sipAccountDeviceList: []` is refused** (50005 "Param invalid"): the line must be named with the null id. An id of 0 and a missing id were not tried. A running phone shows the account until it reloads or reboots. Used first in a removal (below) |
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

HUEPC's existing phones are to show in PhotonVox. On 2026-12-12 the operator moved them by hand from HUEPC's own GDMS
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

On 2026-12-17 every phone on Hickory's list said "Changed only by Photon", and nobody on staff could change anything; HUEPC is to be a completely normal tenant. Why it was so: Hickory was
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

## 9. Removing a phone: its memory and the password it holds (2026-12-17; the order changed 2026-12-20)

A phone removed from PhotonVox still holds the extension's SIP password in its own memory. The rule (2026-12-17): the guarantee is that **the password
it holds stops working**; the factory reset is best effort, and **the removal itself never fails because a reset did not finish**. App/phones/retire.py (a critical module) does
both; app/phones/enroll.py runs them as steps of the removal, each recorded and safe to run again.

**The order of a removal** (decided 2026-12-20, after the first real observation below: the device was deleted right after the reset was asked for, the task ended 4 and the phone was
not wiped; and 2026-12-21: the line is cleared first). The device is **never deleted while its reset task still reads "not over yet" inside its window**, and the phone's line 1 is cleared in GDMS **before** the reset is asked for:

| step | what | when it cannot |
|---|---|---|
| `line_cleared` | for a phone PhotonVox may reset only (the same conditions as the reset: enrolled or converted, not adopted, not a safety line, and not the operator's `--no-reset`): `device/account/configuration` with `sipAccountId` **null** for line 1 (`retire.clear_line`, `GdmsClient.unassign_line`), so the device **stays in GDMS with no account on its line**. The reset task is immediate, and a phone that restarts blank while GDMS still holds its line fetches the old account again (question 5 below: seen, then settled on a real phone). It detaches only this device's line: the account and any other phone on the extension are untouched, so it is done for a shared extension too. The outcome is recorded as `result.line`: `cleared` (also `why` `gone`: GDMS has no such device, 30000/30014/50025, so there is nothing to clear) or `not_cleared` with `gdms_code` | **A refusal does not block the removal**: it is recorded (`not_cleared`), the removal goes on exactly as it did before this step, and the words say "GDMS would not clear the phone's line, so it may come back with its old account (its password no longer works)" (the password is the guarantee). GDMS unreachable or its own service errors: nothing irreversible was done, so the password is killed anyway and the removal is tried again like any step. A phone PhotonVox may not reset: nothing is called and no step is recorded |
| `reset_requested` | `task/add` {taskName, taskType **2**, macList, execType **1**, orgId}, asked while GDMS has the device and it may be online. The task's id, the time it was asked (`reset.requested_at`) and the phone's state then (`phone_online`) are recorded at once | GDMS refuses (30050...): `not_reset`, the removal goes on. GDMS unreachable: the removal is tried again like any step (nothing was deleted: the device stays) |
| `user_unpublished` | (a removal **with the user** only) a version without the user is published: the extension leaves the engine, which kills the password as the next row does for an extension that stays | a publish that fails stops the removal here; the device is still in GDMS |
| `credential_done` | the password: **at once**, it waits for nothing (below) | the removal stops ("Removal stopped", Remove again) because the password is the guarantee; the device is still in GDMS |
| `reset_checked` | **the wait**: `task/list` for the task, first every 3 s, then every 10 s, until it reads **3** (finished), or another status that is not "not over yet" (0, 1 and 2 are: **4** and the rest end the wait), or the task's own **window** has passed (5 minutes: its `endTime - startTime`, plus one look after it), or the operator's limit (`--reset-timeout`, 5-330 s, **default 330**), or the device is gone from GDMS. Every look that changes what is seen is recorded in `reset.statuses` | never blocks: any end is recorded in `reset.ended` and the removal goes on. A look that fails is not evidence. No task id in GDMS's answer: nothing to read, the phone is watched for 45 s |
| `device_deleted` | `device/delete`, **only now**, as before | |
| `gdms_account_removed` | after a new password only: the user is dissociated from GDMS by deleting the SIP account PhotonVox made for the extension (`sip/account/delete`) and PhotonVox's record of it; see below | never blocks (below) |

**A phone that is offline when asked** is waited for the same way, the whole window, unless the operator says `--no-wait`. Decided 2026-12-20: the password is already dead and the device is
still in GDMS holding only the old (dead) password, so waiting costs nothing but time, and it is the only way to learn whether a phone that reconnects inside the window takes the reset (a
hypothesis; question 1 below) - and the only chance a phone that is unplugged but comes back soon has of being wiped (an offline phone whose device is deleted at once is most likely never reset). The
web has no way to skip it; the card says how long it can take. `--no-wait` (the operator's `gdms remove-phone`) looks once and goes on for a phone that was offline when asked (an online phone is always waited for;
`--reset-timeout 5` is the short wait for any phone). The wait never blocks for ever: it ends at the window, or earlier, whatever the phone does.

**While it waits** the Phones page shows "Removing: resetting the phone, up to 5 minutes", the time so far, and, once `credential_done`, "Its password is already changed.", so staff can see the phone is
safe before the reset ends. A phone for the **same user** cannot be added until the removal has finished (409 `phone_leaving`): the device that is leaving is still in GDMS holding the extension's
account, and the new phone's account step would edit that account to the extension's new password, which GDMS pushes to the phone that is leaving.

**A restart in the middle of the wait** is harmless: the wait is measured from `reset.requested_at`, so a worker that takes the removal over (after the lease runs out) goes on from there and never asks
for a second reset (`reset_requested` is recorded); the statuses seen so far are in the result. A removal pressed again also takes over a line it cleared (`line_cleared` with outcome `cleared`; GDMS is not asked to clear it twice: nothing puts the account back). A `not_cleared` is tried again by the new removal. A removal that stopped before the wait and is pressed again takes over the reset it asked for and waits for
what is left of its window (`retire.inherit`), **unless that window and the one look after it have already passed** (an hour later, say: the phone has registered again from GDMS, its device was never deleted, and the old task's status, even a 3, says nothing about the phone now). Then the earlier request is dropped (the password the earlier try changed is still taken over) and this removal asks for a **fresh** reset and waits for it. One whose wait had finished, or whose device was already deleted, is always carried.
**GDMS unreachable when the line is to be cleared or the reset is to be asked** (`device/account/configuration`, `task/add` or the device look fails): the password is killed anyway (the user's extension taken out first, with a user) and the removal is then tried again like any step; the reset is asked for when GDMS answers. The guarantee never waits on GDMS. **The lease**: a run holds its enrollment for 5 minutes (`LEASE_REMOVE_S`, was 10) and **renews it at every look** (compare and set on the value it holds), so the lease never
runs out under a wait that is still going, a dead worker's removal is picked up within 5 minutes, and a run that finds the enrollment taken over by another stops without changing anything more.

**The password** (`rules.credential_plan`): when the enrollment created the user, the user's removal deletes the extension and the GDMS account, so the password dies with them
(`user_removed`). When the extension stays and **no other live phone uses it** (a phone that is itself being removed does not count), a new 24-character password is
**written to the engine unconditionally** (decided 2026-12-18; `retire._rotate`, `passwords.set_password`, the directory cache cleared) and the extension's stored password
is the new one (`rotated`). **No compare, no read of the old password, no "edited since" guard, nothing to put back.** The goal of a removal is that the removed phone's
credential stops working; a refusal would leave it working, which is the worse outcome; a password someone set by hand is overwritten, which is harmless because PhotonVox then holds the
new one; and the old password is meant to die, so it is not read and not kept (`password_rotation.old_sealed` stays empty for a removal). It therefore needs neither the engine's read function (`photonvox_extension_password`,
engine/live/gate-ext-password.sql, H4: never applied on live-a, which is why the removal of extension 207 stopped on 2026-12-17) nor any record of what the engine held. The row is locked
(`for update`) and must be there exactly once for the write. The compare stays **only** for the operator's conversion (`manage-phones`, `convert._engine_to`), which must put the old password back on a failure and must not write over someone else's change.
**What stops a removal's password step** (three things): the extension is **not on the engine** ("PhotonVox cannot find extension N on the phone system's engine (or it is not one PhotonVox manages), so it cannot change its password. Ask Photon to look at it; Remove it again after that.":
deleted in FusionPBX, or in a domain not on the managed list); the engine **refused the write** ("The phone system's engine would not change extension N's password (not_allowed). Ask Photon to look at it; Remove it again after that.": the login lost its UPDATE grant, or the statement itself failed; trying again does not help until it is put right);
and the engine **did not answer** ("The phone system's engine did not answer while the password was being changed (…). Remove it again to finish."). A try that certainly wrote nothing (the first two, and no connection to the engine, with no earlier try) leaves no
rotation record (a record that stayed would be read by the next try, and by the shared-extension rule, as "the engine already holds the new password": a second phone added for the same user would be called not shared and have its password changed under it).
The database's transaction is the evidence: only a failure at the commit itself (`PasswordError.sent`) may have written. A record an earlier try made stays whatever the later try does, except when the extension has gone.
**The new password is not put into GDMS** (decided 2026-12-17: there is no reason to until a new phone is registered to the user). There is no phone to
wait for (it is leaving) and nothing to put back, so none of stage 2's registration wait, restore or undo applies. **The order has changed (2026-12-20)**: the engine now changes **before** the device is deleted, because the device has to stay in GDMS until the reset has ended. That is safe because
nothing ever puts the new password into the device's account while it is there (a removal never does; a new phone's add would, and is refused until the removal has finished), and the device holds only the old password, which the engine refuses. The new password is sealed in `password_rotation` (purpose `removal`) before the engine is written. If the engine cannot be changed, the removal stops ("Removal stopped", Remove again), because that is the guarantee; the reset was asked for and the device is still in GDMS (a phone that is wiped by that reset re-fetches its settings from GDMS and works again, with its old password, which the engine refuses).
A removal that stopped (extension 207 on 2026-12-17, in the old order, after the reset and the device delete) is finished by pressing Remove again: no second reset, no second device delete (`retire.inherit`). Passwords appear in no result, audit record, log or answer.

**The user is dissociated from the extension's GDMS account** (step `gdms_account_removed`, `retire.account`; the rule since 2026-12-17: the removed phone must not end up registered again). A phone's line is cleared first (`line_cleared`, above, with the null id: it only detaches the account from that device; it does not delete it, which is why this step still exists), and then, after the device is deleted and the password changed, **the GDMS SIP account PhotonVox created for the extension (`gdms_sip_account.origin` `created`) is deleted** with `sip/account/delete`, and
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
  phones, so its password was not changed. The removed phone may still hold the password. Reset it by hand." (or, when the reset was seen to finish after the line was cleared: "The phone was reset after its line was cleared in GDMS, so it should hold no password."; or, when the reset finished but GDMS would not clear the line, or the result was written before the line was cleared: "The phone was reset, but it may have loaded its settings again before it was removed. Reset it by hand to be sure."). Nothing says GDMS will wipe the phone later: the device is deleted. A finished reset after a cleared line is taken as the end of it for the phone's own memory (seen on a real phone, question 5); without the clearing the device was still in GDMS with its line when the phone restarted, so the phone could load the old account again. The reset is still asked for. **Known limit**: there is no "also change the password" button, because it cannot be made safe: the
  engine changes first and the other phones learn the new password only when GDMS pushes it to them, and what that takes is the unknown of section 4c. The last phone removed from an extension is the one that changes the password.
- **an extension that was there before PhotonVox managed the phone system** (`original`): never touched, a taken-over domain's hand-built extensions included, even after `manage-phones` made one PhotonVox's.
- **an account GDMS had before PhotonVox** (`account_not_ours`), **a phone with no extension** (`none`).
- **a phone PhotonVox did not enroll** (`adopted`, `not_enrolled`: it has no enrollment of kind "add" that reached the device step without finding the device already in GDMS (`enrollment.result.preexisting`), which is also true of a phone `manage-phones` took over, of an add that stopped before the device, and of a device GDMS had before PhotonVox came to add it; or a safety line, `safety_user`): not reset, password not changed. Hickory's six desk phones and the
  HT801 elevator adapter are adopted: their removal is refused outright (409 `adopted`), and the worker, `retire.ask` and `retire.credential` refuse them again. A phone is removed from GDMS without a reset only if it was never PhotonVox's to wipe.

**The words** (`rules.reset_words`, `rules.credential_words`; on the card, `enrollment.result`, and in `manage gdms remove-phone`'s answer; the rule since 2026-12-20: honest, never "reset" without GDMS's word):
- **"The phone was reset (GDMS confirmed)."** only when `task/list` read **3** (`reset.code` `reset`, `ended` `finished`).
- **"GDMS did not confirm the reset (status N). The phone's password was changed so it cannot register; reset it by hand before it goes anywhere else."** in every other case where a reset was asked for and the password was changed (`requested`; N is the last status read, "it showed no status" when none was). Where the password was **not** changed (a shared or original extension, an account GDMS had first, no extension) the second sentence is "Reset it by hand before it goes anywhere else." and the password's own sentence says it was not changed.
- While the reset is **not over yet** (the wait is under way, or a removal stopped before it, e.g. at the password: `reset.waiting` and no `ended`): "A factory reset was asked for and GDMS has not finished it yet (the last status GDMS showed was N). The phone's password is already changed, so it cannot register." It is not a verdict; `Remove` again waits for the reset and finishes.
- A phone that was **offline** when asked starts "The phone was offline when the reset was asked for." (the same words follow); with the operator's `--no-wait`: "...and the operator chose not to wait for it, so GDMS did not confirm it."
- GDMS gave no task id: "GDMS did not say which task it made, so PhotonVox could not follow the reset (the phone did restart, as a reset makes it / it saw nothing change)."; the device was deleted by someone meanwhile: "The phone's device was no longer in GDMS."
- "The phone was not reset: <why>. It keeps its settings until someone resets it by hand." (`not_reset`: refused, gone, adopted, not enrolled, safety line, skipped).
- The line (`result.line`, `rules.line_words`): "The phone's line was cleared in GDMS before the reset, so it comes back without its account." (`cleared`); "GDMS no longer had the phone, so there was no line to clear." (`cleared`, `why` `gone`); and for `not_cleared` the sentence is also added to the reset's own: "GDMS would not clear the phone's line, so it may come back with its old account (its password no longer works)." (without the bracket where the password was not changed: a shared extension, one that was there before PhotonVox, an account GDMS had first). A phone PhotonVox may not reset has no `line`.
- Apart, for the password: "Its password no longer works." / "Its password no longer works: the user's extension was removed." / the shared sentence above ("... The removed phone may still hold the password.") / the other cases. A registration that already exists on the engine lasts until it expires (the cache entry is cleared; docs/ENGINE.md), so "no longer works" means the next
registration is refused, within the registration's own lifetime, which is the case for a phone that was removed and unplugged.

**What the result records** (`enrollment.result.line`: `code` `cleared` | `not_cleared`, `why` `gone` and `gdms_code` when they apply; and `enrollment.result.reset`; `GET /phones/{id}`'s `enrollment.result` has the sentence, the stored result has the data, and `manage gdms remove-phone`'s answer prints the sentence): `code` (`reset`, `requested`, `not_reset`), `why`, `phone_online` (was it online when asked), `task_id`, `requested_at` (epoch seconds on GDMS client's clock: what the wait is measured from) and
`requested_at_utc`, `window_s` (from the task's own `startTime`/`endTime`, 300 on the real ones), `waited_s`, `ended` (`finished`: status 3; `status`: another status that is not "not over yet"; `window`: the window passed; `timeout`: the operator's limit; `skipped`: --no-wait; `device_gone`; `restarting`/`untracked`: no task id), `task_status` (the last), and
**`statuses`: every change in what was seen, as `{"t": seconds since the request, "task": the task's status or null (not read, or not in the list), "device": "online" | "offline" | "abnormal" | "missing" | null}`** (at most 60 entries; a look that changed nothing is not repeated), so the rehearsal answers its questions from data: every distinct status code GDMS used (read them off this list), whether an offline phone's task moved when the phone reconnected (`device` offline to online, `task` 1 to 2 to 3), and whether a phone whose device is kept reads 3 (the probe).

**The operator** (`python -m app.manage gdms remove-phone <org> <MAC> [--with-user] [--dry-run] [--reset-timeout <s>] [--no-reset] [--no-wait] [--elevator]`): the same removal. `--no-reset` is the emergency escape (the reset is not asked for; the password still stops working); `--no-wait` does not wait out the window for a phone that was offline when asked (one look, then the device is deleted: it
will most likely not be reset); both are kept on the enrollment, are not parameters of the web API (a test sends them and sees them ignored), and a worker that finishes the removal honours them. `--reset-timeout` is 5-**330** s (default 330: the task's 300 s window and the look after it) and clamps what a stored enrollment says. `--dry-run` prints the plan in the order it runs, except the first step, `line_cleared`, which the plan does not list: a removal that resets the phone clears its line before it asks for the reset.
**`gdms reset-probe <org> <MAC> [--dry-run] [--reset-timeout <s>] [--no-wait]`** is the rehearsal's control: it asks for the factory reset of one phone PhotonVox enrolled **and keeps the device in GDMS**, waits like a removal, and prints the result (`reset`, with `statuses`, and `words`). It removes nothing, changes no password and records only an audit entry (`phone.reset_probed`). Refused for an adopted phone, one PhotonVox did not add (**an operator-converted phone, a desk phone that was there before, included**: `not_added`), a safety line (the Elevator, whatever `--elevator` would say) and a phone that is not `ready` or has a run queued (`busy`). It takes no lock: do not press Remove on the phone while the probe waits (a second reset task would be asked for). The phone restarts and fetches its settings
from GDMS again: use a spare one.

### The first real observation (2026-12-17, extension 207)

Connor removed the phone he had enrolled for a new user on extension 207 (MAC EC74D76CE70E, online). The result of that removal shows `task/add` (type 2, immediate) **accepted** a reset (task id **21213744**), `phone_online` true, and
`task/list` said status **2** shortly after (inside the 45 s the removal then waited; never 3). The removal then deleted the device from GDMS and stopped at the credential step (it needed the engine's password-reading function, which live-a does not have). Read read-only on the same evening (`task/list`, `device/list`):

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
nothing about this phone. The removal was finished later by pressing Remove again, which changed extension 207's password and deleted its GDMS account (recorded 2026-12-18; not re-read on the engine since). A phone that was not actually wiped still holds the old password, which the engine refuses.

**What this proves:** GDMS takes a factory-reset task for an online phone and returns its id; the task moved to a running status (2) within seconds, which fits GDMS having handed it to the phone (the status is not documented, so this is the reading, not a proof); a task whose device was deleted inside its window did not end as 3.
**What it does not prove:**
- Whether the phone was wiped. Nobody looked at it, and GDMS no longer knows it. Status 2 is "under way", not "the phone restarted".
- **Offline reset (question 1): not touched at all.** The phone was online.
- **Delete cancels the task (question 2): suggestive only.** The task ended 4, not 3, after the device was deleted at about 45 s, which fits "the delete orphaned it" (GDMS never heard the phone finish), but equally fits "4 is what every reset ends as when read after its window",
  or the phone never confirming. A control separates them: an online phone reset with its device **kept**, `task/list` read after five minutes (3 or 4?).
- **How soon a task reads 3.** The removal of that day waited only 45 s; it now waits the task's window (see the order of a removal, above). If a task only reads 3 once its window has closed (the reboot's `endTime` is its window's end), every removal waits the whole window before it can say
  "confirmed"; the control above also answers it (does an online phone's reset read 3 within a minute with the device kept?).

**Task timing seen on a real phone (2026-12-21, the line-clearing test, an online GRP2602G with its device kept in GDMS):** the factory reset task read **status 3 after about 108 s**, well inside the 5-minute window. That fits "3 when the phone is done" (question 3) rather than `finish_after_window`; it is one observation, so the switch stays. The wait's default (330 s) covers it with room.

**What this changed (2026-12-20).** The suggestion that deleting the device orphaned the running task became the design: the device is deleted only after the task has ended or its window has passed, the password dies first, and the statuses are recorded so the next real removal answers the questions below from data instead of inference.

### What is unproven, and the rehearsal that settles it

Only one real factory reset has been seen (above). The fake GDMS (`tests/fake_gdms.py`) models the task lifecycle (1 waiting, 2 running, 3 finished, 4 ended; the 5-minute window; an offline phone's task) and the unknowns as switches, every combination is tested, and the flow is correct under all of them **because the credential does not depend on the reset**:

1. **Does GDMS apply a reset to a phone that was offline when it was asked, when the phone connects inside the window?** (The suspicion: it resets the instant GDMS sees it.) Switch `apply_pending_on_connect`. Since 2026-12-20 the removal keeps the device in GDMS and waits the window for it, so this is now testable by an ordinary removal.
2. **Does deleting the device from GDMS cancel a task still running?** Switch `delete_cancels_pending` (the real task read 4 after its device was deleted at about 45 s; the removal no longer deletes before the task ends, so this only matters for the operator's `--no-wait` and for a device deleted by hand).
3. **How long does an online phone take, and when does `task/list` say 3: when the phone is done, or only when the window has closed?** `reset_latency_s`, `finish_after_window`. If it is the second, every removal waits five minutes before it can say "confirmed" (safe: the password is dead from the start).
4. The task statuses other than 2, 3 and 4 (the fake's 1 waiting is its own); what `0` and `1` mean; whether task/add's answer carries `taskId` as the reference says.
5. **What a reset phone does if its device is still in GDMS when it boots: settled 2026-12-21 on a real phone** (Connor's test GRP2602G, organization 196883). A phone reset while GDMS still holds its line 1 restarts blank, fetches its settings from GDMS and comes back with the old account (its password is already dead on the engine, so it cannot register, but it is not "like new"). What worked: assign an account to line 1; **clear line 1 with the null id** (`device/account/configuration`, `sipAccountDeviceList [{"sipAccountId": null, "accountIndex": 1}]`: retCode 0; `device/account/status` then showed `sipAccountInfoList: []`); then the factory reset task (type 2). The task read status **3 after about 108 s** for the online phone, and the phone came back with **no account on line 1** (the desired effect). Before the reset, after the clearing alone, the phone **still showed the account until it rebooted or reloaded** (a reboot task made it disappear), so the clearing has to come before the reset, not instead of a reload. The removal now does exactly this order (`line_cleared`, then `reset_requested`). Other shapes were not tried after the null id worked (an id of 0, no id at all). The fake models it (`returns_after_reset_s`, `unassigned`).
6. **What GDMS does when a SIP account that a device holds on line 1 is deleted** (`sip/account/delete`): still not read on a real phone; what **is** known (2026-12-21): the line can be emptied without deleting the account (question 5), and `sipAccountDeviceList: []` is refused (50005 "Param invalid"; the empty list is not a way to clear a line, only the null id is). The device is deleted first in a normal removal, so the account has no device by then; a removal that retries, or a device GDMS did not delete, may find one. The fake empties the device's line; a refusal is handled (`kept`).
7. Whether deleting the account makes a phone still holding it stop registering at once (it should not matter: the engine already refuses the old password).
8. How many `task/list` pages a real organization's task list needs: each look reads the first page (50 tasks) and up to 10; a wait of five minutes is about 35 looks. If GDMS throttles that, lengthen `retire.RESET_POLL_S`.

**The rehearsal** (a spare phone that PhotonVox enrolled for a throwaway user, Connor present; GDMS writes are the point of it). What to read, in this order each time: **the phone** (does its screen restart and show factory setup: the language or "Welcome" screen, no account on line 1? is it blank, or does it come back with the account from GDMS?), **the card** (the Phones page shows "Removing: resetting the phone, up to 5 minutes", the time so far and "Its password is already changed."), **the result** (`reset.statuses`, `ended`, `waited_s`: the `reset_log` of `manage gdms remove-phone`'s answer, or of `reset-probe`'s `reset`; or `select result from enrollment where kind = 'remove' order by created_at desc limit 1`), and **GDMS** (`~/keys/gdms-tools/gdms.py`, read only: `POST task/list` for the task's `status`, `startTime` and `endTime`; `POST device/list` for the device's `status`). Keep the times.

| # | do | expect, and what each outcome means |
|---|---|---|
| **P1. The control, online, device kept** | on a registered spare phone: `gdms reset-probe <org> <MAC>` (look at the phone) | `statuses` `task` 2 then **3**, `ended` `finished`, the phone restarts and is blank or comes back from GDMS: **status 3 means the phone was reset**, and "(GDMS confirmed)" is right. If 3 comes only near 300 s (`t`), `finish_after_window` is the truth: removals will wait the whole window to say "confirmed" (it is safe; consider telling staff). If 3 but the phone shows no sign of a reset: **3 does not mean wiped**; the word "confirmed" is too strong, tell Connor. If it stays 2 and ends 4 (`ended` `status`, or `window`) and the phone is untouched: GDMS does not apply a reset to a phone whose device is kept; the reset cannot be relied on, and only the password protects |
| **P2. The control, offline, device kept** | unplug a registered spare phone, wait until GDMS shows it offline (`device/list`), `gdms reset-probe <org> <MAC>`; **plug it in about a minute later** | `task` 1 with `device` offline, then `device` online and `task` 2 then 3, the phone wiped: **an offline phone does take the reset when it reconnects inside the window** (question 1: yes). If `task` stays 1 after the phone is online and ends 4 at 300 s, the phone is not wiped: **no**, the task is not kept for a phone that was offline when it was asked |
| **A. Removal, online** | Remove an online phone (the page's Remove) | the page counts up to the reset, then "The phone was reset (GDMS confirmed)." `device/delete` comes after the task read 3 in the call order; the phone is wiped; put back on the network it is refused by the engine and shows no account |
| **B. Removal, offline, back inside the window** | unplug a phone, Remove it, plug it in 1-2 minutes later (the card still says resetting) | if P2 said yes: wiped and "(GDMS confirmed)". If not: "The phone was offline when the reset was asked for. GDMS did not confirm the reset (status 4)." at about 5 minutes and the phone is not wiped |
| **B2. Removal, offline, back after the window** | the same, plug it in 10 minutes later | not wiped, and the sentence above; the password is dead either way: the phone shows no working account |
| **B3. `--no-wait`** | `gdms remove-phone <org> <MAC> --no-wait` for an offline phone | "...the operator chose not to wait for it..."; the phone, plugged in later, is most likely not wiped |
| **D, E** | after A and B | as before: the extension's password changed (the old phone fails to register), a shared extension's other phone never dropped its registration, the SIP account is gone from GDMS (Accounts) and a new phone for the same user makes it again |

Turn the answers into the fake's defaults (`apply_pending_on_connect`, `delete_cancels_pending`, `finish_after_window`) and, if the reset can be relied on, into a better word than "did not confirm" where it fits. Write every distinct status code seen in `statuses` into this section.

**One run at a time, and what stays visible** (review fixes, 2026-12-17; the lease 2026-12-20). A removal waits for the reset for up to 330 s, so `enroll.run_one` claims the enrollment before any step: it moves `next_try_at` out by a lease (**5 minutes** for a removal, 2 for an add) in one conditional update, a run that did not win the claim does nothing (the API's background task, the worker's tick and the operator's loop all come through it), and **a removal renews its lease at every look of the wait** (compare and set on the value it holds, so one that was taken over stops). A run that died leaves the lease to run out and the worker goes on, from the recorded request time. `_fail` never moves a phone that is already `removed`. The DELETE and retry routes lock the phone's row while they decide, so a double click is one removal. `GET /phones/removed` lists the last day's removals with their results, which the Phones page shows until each is dismissed (kept in the browser), so "reset it by hand" does not depend on the page that asked for the removal.

## 10. Paging speakers (2026-12-21)

A Grandstream GSC35xx paging speaker (GSC3516, GSC3506, ...; the phone row's model starts with `GSC35`) answers a call by itself **only when the caller's number is on
its own allow list**. PhotonVox keeps that list per speaker (admins edit it on the Phones page) and sends it to the speaker through GDMS. Code: `api/app/phones/paging.py`
(CRITICAL, 100% branch coverage), the routes in `api/app/routes/phones.py`, the call in `api/app/gdms/client.py` (`config_xml`).

**The call.** `POST /oapi/v1.0.0/device/config/xml` (reference: "Configure devices through XML"), a **multipart form**, not JSON. Form fields: `mac` (colon form),
`orgId`, `applyConfig=true` (merge into the device's settings now), and the file as the field `xml` (`config.xml`, `application/xml`). The URL carries `access_token`, `timestamp` and
`signature` only; the signature is the form signature of section 2 (the file counts as its MD5). The file:

    <?xml version="1.0" encoding="UTF-8"?><gs_provision version="1"><mac>EC74D7C1B728</mac><config version="1"><P22313>[["101","User 1"]]</P22313><P22209>0</P22209></config></gs_provision>

The JSON list sits inside the element as text (`&`, `<`, `>` escaped; a quote is plain text there). **Proven by hand on the real GDMS and a GSC3516 on 2026-12-21**: the answer was
`{"data":"","msg":"","retCode":0}` and the speaker let user 101's call through while extension 101 was on its list (the speaker sees the caller as the extension number).
Pinned in `contract/gdms/samples/device-config-xml.request.json` (`verified`). GDMS answering 0 means it accepted the file; a setting can take a minute or two to reach the speaker.
Errors the reference lists for it: 30050 (device not in this organization), 50023 (upload limit), 50007 (invalid MAC), 32008 (no file), 30001 (no MAC), 80002 (XML format error),
30014 (no such device), 14009 (organization not bound); each has a plain sentence in `app/gdms/errors.py`.

**The two settings, and only these.**
- `P22313`, the allow list: `[["number","name"],...]`, up to 150 numbers, the name optional (PhotonVox always writes the pair, with `""` when there is none). Sending it **replaces** the speaker's
  list; `[]` clears it. So PhotonVox always sends the whole list it holds.
- `P22209`, what the speaker does with a number that is NOT on the list: 0 block (the speaker's default), 1 password, 2 auto answer, 3 ringing. **PhotonVox always sends 0**: the allow list
  is the default and the only mode, never "answer anyone". No route or request field can carry another value (a body with one is refused as unreadable).
- `P28127` (the block list) is not used.

**Routes** (`/tenants/{id}/phones/{phone_id}/paging`): `GET` reads it (`supported`, `allow`, `state`, `detail`, `pushed_at`, `people`, `suggest`, `can_edit`, `unavailable`); `PUT` with `{"allow":
[{"number","name"?}]}` validates, saves, sends and answers the saved state; `POST .../paging/push` sends the saved list again. A number is 2 to 15 digits with an optional leading `+`, or a star
code (`*` and 1 to 14 digits); trimmed, no duplicates; a name is up to 64 characters with no control characters; at most 150 numbers. A send that fails keeps the list and says so (`state` "failed",
`detail` "Saved, but the speaker was not updated: <why>. Try again."). The audit records `phone.paging_allow_set` (`phone.paging_pushed` for the resend) with who and how many numbers, never the
numbers or names. The list and the last outcome live on the phone row (migration 0025: `paging_allow`, `paging_pushed_at`, `paging_push_state`, `paging_push_detail`).

**Who may.** The same people who manage phones: `vox.phone.control` (owner and admin; it is the capability for changing what a phone is set to: reboot, re-provision, reset), at the speaker's
site. Looking needs `vox.phone_system.view`. Another organization's phone reads as "not found". A speaker must be `ready` (not being set up, failed or removed), the model must be `GSC35*`, and
PhotonVox's GDMS connection must exist (else 409, nothing saved).

**Adopted phones.** Nothing is ever pushed to a phone adopted from GDMS (section 4a, 4b), so Hickory Church's ordinary phones stay as they are. **A paging speaker is the one deliberate exception**,
allowed in an adopted phone system and for an adopted phone, for this feature only and only for `P22313` and `P22209`: the speaker's list is what an organization's admins must be able to keep,
and no SIP account, password or other setting of it is touched. The model is the gate, checked by the route and again by `paging.push`; a phone whose model does not start with `GSC35`
is never sent anything (a 409 `not_a_speaker`, adopted or not). The model comes from GDMS's device list (the status job fills `phone.model`): a speaker added a moment ago may read as "not a
paging speaker" until its first status read.

**The page.** The Phones page shows "Who can page it" on a ready GSC35 phone, an adopted speaker included, to a person who has both `vox.phone.enroll` (the page's actions) and `vox.phone.control` (what the API needs). The list opens
from the API's own word (`can_edit`, `unavailable`, `max`), so a speaker that cannot be changed now says why and its controls are off. An empty list shows "Nobody can page this speaker yet." and asks "Nobody will be able to page this speaker. Save anyway?"
before it replaces a list that was not empty. A speaker never sent to shows "PhotonVox cannot read the speaker's current list. Saving replaces it with this one." and asks once before the first save. "Allow everyone in this phone system"
adds only the people in the phone system (drafts too, marked "not live yet"), cut to what fits under 150, and says how many were left out. Names are cut to 64 letters (a person's name can be 100). A number is checked as the server checks it, and a row the
API names in a refusal carries the message. The list is not updated automatically when someone is added: the page says to open it again after adding someone. Door stations come from `suggest` as quick-add buttons. PhotonVox cannot read the speaker's list back,
so it only ever shows the list it last sent.

**Paging groups.** What number a paging GROUP presents to a speaker (the group's extension or the caller's) has not been proven on a real speaker: test a group call before relying on a list of extensions.

**Not done.** Reading the list back from the speaker (GDMS has no read for a P-value here): PhotonVox shows the list it last sent. A list edited on the speaker's own page is replaced by the next send.

## 11. Phone buttons (2026-12-23, off)

The same call (`device/config/xml`) carries the buttons of a GRP26xx: every key's four P-values and four settings they need, one phone at a time, only what somebody confirmed for that phone. Before it, PhotonVox reads
`device/list` (online?) and `device/account/status` (on a call? then it waits), and after it `device/list` again (`isSynchronized`, `lastTime`). All of it in docs/PHONE-BUTTONS.md; not proven on a real phone. Never for an
adopted phone (section 4a).
