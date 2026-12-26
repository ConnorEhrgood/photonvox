# A3 push: waking the Android app for a call (lane G)

**Status:** built 2026-12-20 on branch `a3/g`; tested against a fake FCM and token endpoint, not against Google (no Firebase project yet,
GATE A3a items 4 and 5). Design: [ARCHITECTURE §18a "Calls that ring when the app is closed"](ARCHITECTURE.md#calls-that-ring-when-the-app-is-closed-decision-22)
(decision 22) and [A3-ANDROID.md](A3-ANDROID.md); the contracts are [calling/v1](../contract/calling/v1/README.md) (the push signing string)
and [gateway/v1](../contract/gateway/v1/README.md) (the registry's `push`, the status's `push`).

## 1. The path

```
app (PVPush)                vox-api                         vox-gateway                         FreeSWITCH      FCM
  token ──────────────────▶ sealed in app_device ──────────▶ registry (inside the seal) ·
                            (enroll, pair, self/push)         keeps the device REGISTERed ───────▶
                                                              ◀──────────── INVITE (no session) ── caller
                                                              180 at once ──────────────────────▶
                                                              push {t:call, c, n, name} ───────────────────────────▶ device
  ◀──────────────────────────────────────────────────────────────────────────────────────────────────────────────────
  connect, ready ──────────────────────────────────────────▶ claims the held call ·
  ◀─────────────────────────────────────────────────────────  ring {call_id: c, sdp, ice}
  answer ──────────────────────────────────────────────────▶ 200 ─────────────────────────────────▶
```

## 2. Registering a token (vox-api)

| Where | What |
|---|---|
| `POST /tenants/{tid}/me/devices`, `POST /devices/v1/pair` | an optional `push: {"kind": "fcm", "token": "…"}` beside the proof. Only `android` devices; a token is `^[A-Za-z0-9_:-]{20,1000}$`; anything else is 422 (`push_platform` is for the self route below) |
| `POST /devices/v1/self/push` (no bearer) | `{"device_id", "push": {kind, token}, "proof": {"t", "sig"}}`; `sig` over `photonvox-push.v1\n<device_id>\n<kind>\n<token_sha256>\n<t>` with the device's own key (`pushProof()` in `@photonvox/calling`) |

The self route answers 200 `{}`, or: **404** for an unknown or signed-out device and for a signature that does not hold (one answer, so a
device id is never confirmed); **422 `stale_proof`** for a `t` more than 5 minutes off or not later than the last accepted one
(`app_device.push_proof_t`: a captured request never puts an older token back; a retry signs a fresh `t`); **422 `push_platform`** for a
device that cannot be woken by FCM; **429** for the throttles (30 a minute per address, 600 host-wide, 20 an hour per device, the last counted
only for a request whose signature held). A token that did not change touches nothing and does not bother the gateway. Signing a device out
(the user's, an admin's, a hook's or the sweep's) also drops its sealed token and sets `wake` to `none`.

The token is `Fernet`-sealed under SECRETS_KEY in `app_device.push_token_sealed` (a column since 0011), is unsealed only to build the
registry snapshot, and is never in an API answer, a log line or an audit row (`device.enrolled` and `device.paired` say `wake: "fcm"`;
`device.push_updated` says the kind). The database role the app uses cannot change `wake` or the token (the column grant of 0011 is
unchanged). **Migration 0023** widens `ck_app_device_wake` to `none | fcm` and adds `push_updated_at` and `push_proof_t`. The lead's brief
named 0018 and a chain through 0016; production's head was 0022, so it is 0023 after 0022.

## 3. The registry and the status (contract/gateway/v1)

An active device that is woken by push is `{"wake": "fcm", "push": {"kind": "fcm", "token": "…"}}` in the sealed snapshot; `wake: "none"` never
has `push`, and a tombstone has neither. A device whose sealed token no longer opens (a key rotated out of SECRETS_KEY) is sent as `none`, so
the snapshot is never refused for it. `GET /v1/status` gains an optional `push` block: `enabled`, `sent`, `canceled`, `failed`, `retried`,
`invalid_tokens`, `claimed`, `unclaimed` (counts since the start, never a token).

## 4. The gateway

**Credential.** `/etc/vox-gateway/credentials/fcm-service-account`, the Firebase service account key file (JSON): root 0600, handed to the unit
by `LoadCredential=` through a drop-in that exists only while the file does, read once at start, never printed or logged (`fcm.Account` prints
`[redacted]` however it is formatted). `vox-gateway -check` reads it (a file that is not a service account key refuses to start, naming what is
wrong, never what it holds). Without it the gateway wakes nothing and behaves as in A1. `gateway/install.sh <host> <key> --fcm-service-account
<file>` checks the file with the gateway's own `-check` on this machine first, then writes it on ssh's input (base64 on one line, no command
line, no output); the same file is kept, a different one replaces it with the old kept as `.old-<time>`.

**Sender** (`internal/push/fcm`, standard library only). An access token comes from a JWT (RS256, `kid` the key id; claims `iss` the account,
`scope` `firebase.messaging`, `aud` its `token_uri`, `iat`, `exp` an hour later) posted to the token URI; it is kept until 10 minutes before it ends
and renewed in the background (`Run`), so no push waits for one. The message is
`POST https://fcm.googleapis.com/v1/projects/<project_id>/messages:send` with `Authorization: Bearer …` and
`{"message": {"token", "data": {t, c, n, name}, "android": {"priority": "HIGH", "ttl": "30s", "collapse_key": <call id>}}}`.

| FCM says | The gateway |
|---|---|
| 200 | counted `sent` (or `canceled`) |
| 5xx, 429, no answer | retried after 200 ms, then 600 ms (a `Retry-After` is honored up to 2 s, longer is not waited for); then `failed` |
| 401 | one new access token at once (never a loop), then retried; a second 401 is `failed` |
| 404 `UNREGISTERED` / `NOT_FOUND` | the token is dropped **in memory** (`invalid_tokens`): the device is unregistered from FreeSWITCH and nothing more is sent for that token until the registry carries another. vox-api reads which devices these are every 5 minutes (`GET /v1/devices/unwakeable`; below). A restart or a new snapshot with the same token tries it once more |
| 400, 403, other | rejected at once, not retried, the token kept |

**Calls** (`internal/calls/push.go`). A device with `wake: fcm` and a token FCM still knows is kept registered with FreeSWITCH with **no
session** (registered at start and when its domain's registry changes). An INVITE for it, with no live session: 100 and 180 at once; the call
is held (ringing, in the device's call table, with FreeSWITCH's offer); the push goes out in its own goroutine, normally within a few
milliseconds (a test holds it to 200 ms); the call waits for the device to connect and claim it, FreeSWITCH's CANCEL, or `Timings.Ring` (120 s,
FreeSWITCH's call_timeout beats it). When the device connects, `Attach` claims every held call and sends `ring` for each after `ready`
(`ready.calls` never lists them). A caller that hangs up, another registration that answers (Reason `SIP;cause=200`), a ring that runs out,
or a device signed out ends the held call; **a cancel push** (`t: cancel`, `c`, and `r`: `gone` when the caller hung up or the ring ran out, `answered` when another phone or app took it, left
out when the gateway gave the call up itself; the same collapse key, so it replaces an undelivered call push) is
sent when no session was told (the device had not connected, or its socket had gone), after the call push's request has finished, so it can
never overtake it, and only if that push was accepted. A device that declines gets no cancel push. A device that cannot be woken (no token, no
credential, a token FCM dropped, a revoked session) keeps the A1 answer: 480.

A caller who hangs up after the app claimed the call but while the ring waits for its ICE servers: the app gets `cancel` and the ring is
dropped (`call.ringMu`, `cancelTold`), so a `ring` never follows a `cancel` for the same call. An app that answers or declines a call the gateway
has dropped gets `call_gone`, and must dismiss its ring screen on it. A call whose push failed for good stays held for the ring time (the desk phone
rings meanwhile); ending it with 480 sooner is a possible follow-up after GATE A3.

**Signed out while the app is not connected** (2026-12-24): a device whose tombstone arrives (its user signed it out from elsewhere, an admin did, or "Sign out everywhere" at PhotonID) and that has no session gets
one last push, `t: signed_out`, kept 28 days for a phone that is switched off. The app's native side then shows a notification that the phone neither rings nor calls 911 over PhotonVox (`SignedOutNotice.kt`). Before, it went
quiet without a word. The token is the one the gateway still holds from the snapshot before: the tombstone has none. A device with a session hears it there (`signed_out`, 4410) and says it itself, also out of sight; one in
a 911 call is told nothing until the call is over; a domain that is only dropped tells nobody.

**Logs and metrics.** `push_sent`, `push_failed`, `push_token_refreshed`, `call_held`: call id, the device's first 8 digits, the token's SHA-256
prefix (`push_ref`, 8 hex digits), attempts and milliseconds, never a token, an access token, a name or a number (the bed's canary sweep fails a
test for any). Counters are in `/v1/status` (section 3).

**What vox-api does with it** (December audit, 2026-12-23).
- Its sweep reads which phones the gateway cannot wake (`GET /v1/devices/unwakeable`) into `app_device.unwakeable_at`; Users and My phone say "Can't be
  woken". A phone FCM no longer knows, that has read so for a week and of which nothing was seen for 30 days (no connection, no report, no new address), is
  signed out. The week is for a phone that only sits there: the gateway learns that an address is dead from the first call to it, and opening the app on
  that phone gives it a new one. Nobody is signed out while the gateway has no push credential (`push.enabled` in its status).
- A push address belongs to the device that registered it last: vox-api clears it from every other device, in every organization
  (`device.push_moved` in the audit log).
- A phone tells vox-api that its person confirmed the 911 notice, that 911 was dialed in the app, and what keeps it from ringing
  (`POST /devices/v1/self/report`, contract/calling/v1 README). The first two are kept in `app_device_event` (never digits, never a location; no end
  date yet), the last on the device. A 911 dial whose dialer did not open is staff's problem `app_dialer_failed`, emailed at once unless
  `MONITOR_ALERTS=off`.

## 5. Not done, for the lead

- An app idle for 30 days is not unregistered by the gateway (ARCHITECTURE §18a) as long as FCM knows its address.
- iOS (APNs VoIP) is the same interface (`push.Pusher`) with a second sender; `registry.schema.json`'s `push.kind` gets `apns` then.
- Not run against Google: the first push to a real device is GATE A3's.

## 6. Tests

`make test-gateway` (the new packages `internal/push` and `internal/push/fcm` are in the 100% gate; `internal/calls/push_test.go` is the
hold-and-claim bed over fakefs), `make test-calling`, `tests/unit/test_devices.py`, `test_gateway_registry.py`, `test_calling_contract.py`,
`test_gateway_contract.py`, and on LXC 800 `tests/api/test_device_push.py`, `test_migrations.py`, `test_devices.py`, `test_gateway_push.py`.
