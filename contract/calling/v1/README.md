# contract/calling/v1: device ↔ vox-gateway

**Status:** built in P1 (2026-12-11). The spec is [docs/A1-PLAN.md §6.1–6.3](../../../docs/A1-PLAN.md#6-contract-contractcallingv1); where this
file is more exact (patterns, ranges, the shapes of acks), this file and `calling.schema.json` win.

The messages a PhotonVox app device and vox-gateway exchange over `wss://<gateway host>[:port]/v1/device`, subprotocol `photonvox.calling.v1`
(an upgrade without it is refused with HTTP 400). TLS always. **No message carries a SIP credential**: the only credential is a short-lived
TURN REST credential inside `ice.servers[]` (`test_no_device_message_can_carry_a_sip_password`).

## Files

| File | What |
|---|---|
| `calling.schema.json` | JSON Schema 2020-12: one `$def` per message, a top-level `oneOf` of them, and `$defs/to_gateway` and `$defs/to_device` (what each side may receive). `additionalProperties: false` on every object. |
| `samples/<type>.<n>.json` | Valid messages: every message each side receives has at least one. |
| `invalid/<what>.<case>.json` | `{why, direction, field, message}`: a message the side `direction` must refuse, with **one** thing wrong, and the field that names it. |
| `vectors.json` | The signing strings with TEST-ONLY keys, plus strict base64url, the connect host and pairing-code normalization. Written by [`../../make_vectors.py`](../../make_vectors.py). |

They are checked from three languages, each with its own JSON Schema validator and its own reading of every rule:

| Language | Tests | Holds to the files |
|---|---|---|
| Python | `api/tests/unit/test_calling_contract.py` (jsonschema `Draft202012Validator`) | the schema, samples, invalid cases, vectors (RFC 6979 signatures reproduced byte for byte), and that `make_vectors.py` writes exactly the committed files. It also walks the schema for any place a frame could carry a field no rule names (an object without `additionalProperties: false`, an array without `items`, a node without a type; `$defs/result` is the one dispatcher), so `test_no_device_message_can_carry_a_sip_password` covers every field |
| Go | `gateway/internal/protocol/contract_test.go`, `vectors_test.go` (santhosh-tekuri/jsonschema/v6, test only) | `protocol.Decode` accepts a sample exactly where the schema does, encodes it back to itself, and refuses each invalid case naming the same field; the patterns, enums and codes are the schema's; the vectors (signatures reproduced byte for byte) |
| TypeScript | `packages/calling/test/contract.test.ts` (ajv 2020, strict), `test/guard.test.ts`, `test/web/vectors.test.ts` (WebCrypto) | the same for `guardToDevice`/`guardToGateway` (`src/core/protocol/guard.ts`, 100% lines and branches); WebCrypto checks the signatures (it signs at random, so it does not reproduce them) |

"The field named" is a JSON pointer. A missing or unknown property names the property itself (`/body/sig`), not its object; `""` is the
frame. The decoders report the first problem they find, so each invalid case has exactly one.

## Envelope

```json
{"id": "m-0003", "type": "call", "ts": "2026-12-15T14:03:11.402Z", "body": {"call_id": "…", "to": "202", "sdp": "v=0…"}}
```

| Field | Rule |
|---|---|
| `id` | `^[A-Za-z0-9_-]{1,64}$`, idempotent per session; an `ack` names it |
| `type` | one of the types below that the receiving side accepts |
| `ts` | RFC 3339 in UTC **with milliseconds**: `2026-12-15T14:03:11.402Z` (no offset, no other precision) |
| `body` | an object; its shape depends on `type` |

Every message except `ack`, `hello`, `signed_out` and `going_away` is acked within 10 s. The gateway sends `ping` every 25 s and the device acks
it; the device treats 60 s without any message as a dead link. A frame is at most 65,536 bytes (larger closes with 4413).

## Messages

G = gateway, D = device. "Feature" is the name the gateway announces in `hello.features` before a device may use the message.

| Type | Dir | Body | Ack result | Feature |
|---|---|---|---|---|
| `hello` | G→D | `{protocol: 1, nonce, server_time, expires_in_s: 5–120, features: [name…]}`; the first frame | not acked | core |
| `connect` | D→G | `{device_id, sig, platform: browser\|desktop\|ios\|android, app_version, resume?: [call_id ≤ 16, unique]}` | `ready` (below). A failure is a close (4401, or `signed_out` then 4410), never an ack | core |
| `ping` | G→D | `{}` | `{}` | core |
| `ice` | D→G | `{}` | `ice_config` `{servers: [{urls: [1–4], username?, credential?}] ≤ 8, ttl_s: 60–86400}`; a `credential` comes with its `username` | core |
| `call` | D→G | `{call_id, to, sdp}` | `{}` = setup started; then `progress`, `answered` or `bye` | core |
| `progress` | G→D | `{call_id, state: trying\|ringing\|early, sdp?}` | `{}` | core |
| `answered` | G→D | `{call_id, sdp}` | `{}` | core |
| `ring` | G→D | `{call_id, from: {number, name?}, sdp, ice: ice_config}` | `{}` = ringing on the device | core |
| `answer` | D→G | `{call_id, sdp}` | `{}`, or error `call_gone` | core |
| `decline` | D→G | `{call_id, reason: busy\|decline}` | `{}` | core |
| `cancel` | D→G | `{call_id}` (own unanswered outgoing call) | `{}` | core |
| `cancel` | G→D | `{call_id, reason: answered_elsewhere\|caller_gone\|timeout}` | `{}` | core |
| `bye` | both | `{call_id, reason?: hung_up\|remote_hung_up\|failed\|transferred\|signed_out\|shutdown\|lost, sip_status?: 300–699}` | `{}` | core |
| `reoffer` | both | `{call_id, sdp, purpose: hold\|resume\|ice_restart\|remote}` | `{sdp}` (the answer) | `hold` |
| `dtmf` | D→G | `{call_id, digits, duration_ms: 40–400}`: the SIP INFO fallback; RFC 4733 in the media is the primary path | `{}` | `dtmf` |
| `transfer` | D→G | `{call_id, to}` (blind) or `{call_id, replaces}` (attended), never both | `{}` once the transfer is done: the REFER's final NOTIFY reports a 2xx (2026-12-12, P6b; before, once the REFER was accepted). Otherwise an error with the result's `sip_status` (`not_allowed`, `busy` and so on), `call_gone` when the call ended meanwhile, or `timeout` when no result came. The gateway's `bye` of the call comes before this ack when the call ended first, and says `transferred` only for a transfer that took the call. After a `timeout` with the call still up, a later `bye {transferred}` means the transfer went through after all | `transfer` |
| `transfer_progress` | G→D | `{call_id, status: trying\|ringing\|done\|failed, sip_status?: 100–699}` | `{}` | `transfer` |
| `park` | D→G | `{call_id}`: the next free slot; a device never names one | `{slot: "5901" \| null}` | `park` |
| `pickup` | D→G | `{call_id, slot, sdp}` | like `call` | `park` |
| `line` | G→D | the line (below), when the registry changes this device's line | `{}` | core |
| `presence_watch` | D→G | `{stale?: true, parties?: true}` (the device's own domain). `parties: true` (sent only when `parked_party` is announced) asks that each parked call carries who is parked (`parked[].from`); a watch that does not ask is sent the entries without it. `stale: true` asks to be told when the states go out of date and when they are current again; a device sends it only when `presence_stale` is announced | `{states: [presence_state] ≤ 2000, parked: [{slot, since, from?: {number, name?}}] ≤ 100}` | `presence` (`stale`: `presence_stale`) |
| `presence_unwatch` | D→G | `{}` | `{}` | `presence` |
| `presence` | G→D | `{changes: [presence_state], parked?: [{slot, since, from?: {number, name?}}], stale?: true\|false}`; only to a device that is watching. `parked` left out: parking did not change; `parked: []`: no call is parked now. `stale` only to a watch that asked for it: `true`, the gateway cannot read the states now and the device's are the last known; `false`, they are current again, the changes since in the same message; left out, no change | `{}` | `presence` (`stale`: `presence_stale`) |
| `signed_out` | G→D | `{reason: signed_out\|revoked\|removed}`, then close 4410 | not acked | core |
| `going_away` | G→D | `{retry_after_ms: 2000–5000}`, then close 1012 | not acked | core |

**The line:** `{user, extension, name, ring: everywhere|app|desk, state: ready|unavailable, reason?}`. `reason` is present exactly when the
line is unavailable: `registry_stale`, `credential_refused`, `no_credential` or `engine_unavailable`.

**`ready`** (connect's ack result): `{session: ^[A-Za-z0-9_-]{8,64}$, line, features, limits: {calls: 1–10, message_bytes: 1024–1048576},
ice: ice_config, calls: [{call_id, state: setup|ringing|active}] ≤ 16}`.

**A device's calls:** a device holds at most `limits.calls` calls at once (3 in A1), but emergency calls bypass that cap
([A1-PLAN §10.7](../../../docs/A1-PLAN.md#107-limits-all-in-memory-one-process)), so the two lists of a device's calls, `connect.resume` and
`ready.calls`, hold up to 16: `limits.calls` at its most (10) and six emergency calls beside them. The gateway never holds more than 16
calls for one device (a 17th call of any kind is refused with `too_many`), so `ready.calls` always lists every call it holds. A newer
session takes over the calls its `resume` lists; the gateway ends a call left out after the 30 s grace, **except an emergency call**, which
it keeps until the far end hangs up or the device sends `bye` for it (D15).

**The order of a device's requests:** the gateway answers them one at a time, in the order sent, and some wait on the engine for seconds (a
transfer's result, a park's slot, a re-INVITE, a first presence read). **An emergency call never waits behind them** (2026-12-12, A1-PLAN
P6c): a `call` to a number the engine's emergency route takes (911 or 933, alone, after an outside-line 8 or 9, or after a `*NN` code,
and the gateway's own extra numbers as listed) and every later request naming that call are answered beside the others at once, in their
own order, and so is `ice` (it waits on nothing and changes nothing, and a device may ask for fresh servers just before it dials). A call
to 112, 1911 or another number that may be a colleague's extension is not one: it can be held, transferred and parked, and those waits
must never hold up a 911 call. So a device may get a 911 call's ack, or an
`ice` ack, before the ack of a transfer it sent first; every other ack keeps the order its request was sent in, and one call's acks
always do.

**`presence_state`:** `{extension, state: available|ringing|on_call|offline, since}`.

**What vox-gateway's presence says** (P11, [A1-PLAN P11 "Built"](../../../docs/A1-PLAN.md#p11-presence-spec-101-internalpresence-115-133);
nothing here changes a field). The states are read from vox-agent's `live` on the engine, every 2 s while a device watches: `available`, a
phone registered for the extension on any profile (a desk phone, an app device) with no call; `ringing`, a call rings one of its phones;
`on_call`, it is placing, on or holding a call (call waiting reads as on a call); `offline`, nothing registered. An extension the gateway
never named is offline. `since` is when the gateway saw the state begin (an extension first seen ringing or on a call: its call's start).
The snapshot holds at most 500 states; a larger phone system's other states follow the ack as `presence` messages, which may also come before
the ack (a device applies them after the snapshot, in order). A watch the gateway cannot answer now (its last `live` failed or is older
than 30 s, or a phone system nobody watched gives none within 500 ms) is refused `engine_unavailable` with `retry_after_ms`, at once: a
watch never holds the device's other requests for longer than that first read, and never an emergency call's (those skip the queue:
A1-PLAN P6c). Nothing of a watch is sent after the ack of the
`presence_unwatch` (or of the second `presence_watch`) that ends it, so a device that watches again on one session waits for that ack
first, and never takes an older change for one that came before the new snapshot. A signed-out device's session (kept for an emergency
call, D15) may not watch: `not_allowed`. A failed `live` changes no state. Once `live` has failed for longer than 30 s (the last good
read is older than a new watch may be served), a watch that asked (`presence_watch {stale: true}`, feature `presence_stale`, 2026-12-12,
A1-PLAN P6c) is told `presence {changes: [], stale: true}` once: the states it holds are the last known, and an app shows them so. The next
good read tells it the changes since with `stale: false`. A watch that did not ask is told nothing of it, as before (an app built before
`presence_stale` keeps the last states as if current). A leg of an outside call whose caller ID looks like an extension is not that
extension's (vox-agent 0.5.0 says whose host the leg names).

**Acks:** `{ack: <id>, ok: true, result}` or `{ack: <id>, ok: false, error: {code, detail, sip_status?: 300–699, retry_after_ms?: 1–3600000}}`;
never both `result` and `error`. A result's shape is told by its first field, in this order: `session` (ready), `servers` (ice_config),
`sdp`, `slot` (park), `states` (presence_watch), otherwise `{}`. `detail` is one plain sentence of at most 300 characters with no control
characters.

**Error codes:** `bad_request`, `unknown_call` (also for another device's call, so call ids cannot be probed), `call_gone`, `not_allowed`,
`busy`, `too_many`, `line_unavailable`, `engine_unavailable`, `timeout`, `not_supported`, `draining`, `internal`.

**Close codes** (`$defs/close_code`, so the three languages share the list):

| Code | Meaning |
|---|---|
| 1000 | Normal |
| 1012 | Restarting (after `going_away`) |
| 4400 | Bad message, or no subprotocol |
| 4401 | Not authorized: the same for every authentication failure. **Never proof of revocation**: a device does not wipe on it |
| 4408 | No `connect` within 10 s |
| 4409 | Replaced by a newer session of the same device |
| 4410 | Signed out: sent only after a valid signature by a revoked key, so the device wipes its key |
| 4413 | Message too large |
| 4429 | Too many connections, failed connects or messages |

## Forms

| Name | Form |
|---|---|
| `call_id`, `device_id`, `replaces` | a lower-case UUID |
| `nonce` | 32 bytes in canonical base64url without padding (43 characters, the last one of `AEIMQUYcgkosw048`) |
| `sig` | ECDSA P-256 over SHA-256 as IEEE P1363 `r‖s` (64 bytes) in canonical base64url (86 characters, the last one of `AQgw`). **DER is refused** by the form alone |
| `to` (and a blind transfer's target) | `^\+?[0-9*#]{1,32}$`: never a SIP URI, so a device cannot name a domain or a header |
| `digits` | `^[0-9*#A-D]{1,32}$` |
| `sdp` | at most 16,384 characters, starting with `v=0`; full offers and answers (non-trickle ICE). A device's must be one `m=audio` line over `UDP/TLS/RTP/SAVPF` (its offers) or `RTP/SAVPF` (its answers to FreeSWITCH, which offers that word) with a fingerprint, ICE credentials and a known codec, without `a=crypto` or any other media line; else `bad_request`. The gateway hands FreeSWITCH its own rebuilt copy and leaves out lines it does not know (December audit, VOX-B-7; what every WebRTC app sends passes) |
| `slot` | `^[0-9]{1,4}$`: the slot's digits. FusionPBX 5.5.12's valet slots are `*5901`–`*5999` (SPIKES §2e), so slot `5901` is dialed as `*5901` |
| `extension` | `^[1-8][0-9]{1,4}$`; `user` is the document's user key, `^[a-z0-9][a-z0-9_-]{0,39}$`; `name` the document's label |
| `app_version` | `^[0-9A-Za-z][0-9A-Za-z.+_-]{0,39}$` |
| `from.number` | `^[0-9A-Za-z+*#._-]{1,64}$` (an extension, a number or `anonymous`); `from.name` 1–80 characters, no control characters. The gateway makes both from whatever caller ID FreeSWITCH sends (below) |
| ICE `urls` | `stun:`, `stuns:`, `turn:` or `turns:`, at most 256 characters; `username` and `credential` 1–128 printable ASCII |
| feature names | `^[a-z][a-z0-9_]{0,31}$`. Known in v1: `hold`, `dtmf`, `transfer`, `park`, `presence`, `presence_stale` (P6c), `parked_party` (2026-12-20). A device ignores names it does not know |

Integers follow JSON Schema: `40.0` is the integer 40. Lengths count characters (code points).

**Caller ID.** A trunk may send any caller ID: none, spaces, `%2B`-escaped digits, a long or tab-holding name. The gateway never refuses
to ring for it (an app would stay silent); it normalizes the From header's user part and display name into `from` (Go:
`protocol.NormalizeCaller`):

- **number:** each `%XX` escape is decoded once, every character but `0-9 A-Z a-z + * # . _ -` is dropped, and the rest is cut to 64. When
  nothing is left, the number is `anonymous`. So `555 1234` → `5551234` and `%2B15551234567` → `+15551234567`.
- **name:** each control character (U+0000–U+001F, U+007F) becomes a space, spaces are trimmed from both ends, and the rest is cut to 80
  code points and trimmed again. When nothing is left, `name` is left out.

`vectors.json` `callers` holds inputs and the only acceptable `from`.

## Signing strings (§6.3)

Newline-joined UTF-8 (every field is ASCII). The signature is ECDSA P-256 over SHA-256, P1363 `r‖s`, base64url without padding.
`key_sha256` is the lowercase hex SHA-256 of the device's SPKI DER.

| Label | String |
|---|---|
| connect | `photonvox-connect.v1\n<device_id>\n<nonce>\n<host>` |
| enroll | `photonvox-enroll.v1\n<tenant_id>\n<user_key>\n<key_sha256>\n<unix t>`, accepted within ±300 s |
| pair | `photonvox-pair.v1\n<normalized code>\n<key_sha256>\n<unix t>`, accepted within ±300 s |
| push | `photonvox-push.v1\n<device_id>\n<kind>\n<token_sha256>\n<unix t>`, accepted within ±300 s and only for a `t` later than the last one accepted for the device (A3, D14). `<kind>` is `fcm`; `<token_sha256>` is the lowercase hex SHA-256 of the push token's UTF-8, so the signature binds the token and the string never carries it. It signs the device's request to `POST /devices/v1/self/push` (vox-api, not the gateway), with the key the device enrolled |
| sign_out | `photonvox-sign-out.v1\n<device_id>\n<unix t>`, accepted within ±300 s. It signs `POST /devices/v1/self/sign-out` (vox-api): the person signed out on the device |
| report | `photonvox-report.v1\n<device_id>\n<report_sha256>\n<unix t>`, accepted within ±300 s. `<report_sha256>` is the lowercase hex SHA-256 of the report text's UTF-8, exactly as sent. It signs `POST /devices/v1/self/report` (vox-api) |

**`<host>`** is taken from the URL the device stored at enrollment, never from the gateway's `hello`: its host in lower case, with `:port`
unless the port is 443, and an IPv6 address in brackets (`wss://GW1.Vox.Example/v1/device` → `gw1.vox.example`,
`wss://[fd00::60]:8443/v1/device` → `[fd00::60]:8443`). The gateway accepts only hosts in its `VOX_GATEWAY_PUBLIC_NAMES`.

**A pairing code** as typed is normalized by removing `-` and spaces, refusing anything that is not then 8 ASCII letters and digits, and
upper-casing: the result must be 8 characters of `ABCDEFGHJKLMNPQRSTUVWXYZ23456789`. Non-ASCII is refused *before* upper-casing, because
Python and JavaScript upper-case `ß` to `SS` (and `ﬀ` to `FF`) and Go does not.

**base64url** is strict everywhere: the 64 characters only (no padding, no `+` or `/`, no whitespace; note that Go's decoder skips `\r` and
`\n` even in `Strict()` mode, so check the characters first), and canonical (no stray bits in the last character).

## Push registration (A3, D14)

A device that can be woken by push tells vox-api where, in three places. None of them is a message on the gateway socket: the gateway learns
the token only from vox-api, inside the sealed registry (`contract/gateway/v1`).

| Where | Body |
|---|---|
| Enrollment (`POST /tenants/{tid}/me/devices`) and pairing (`POST /devices/v1/pair`) | an optional `push: {"kind": "fcm", "token": "<FCM registration token>"}` beside the proof. A token is `^[A-Za-z0-9_:-]{20,1000}$`; only `android` devices may send one |
| A rotated token (`POST /devices/v1/self/push`, no bearer) | `{"device_id", "push": {"kind", "token"}, "proof": {"t", "sig"}}`, `sig` over the push string above. 200 `{}`; every failure of the lookup or the signature is the same 404; a stale or repeated `t` is 422 `stale_proof` |

Enrollment and pairing also take an optional `emergency_notice`: the version of the 911 notice its person confirmed before calls were turned on (letters, digits,
`.`, `_` and `-`, up to 40). The web app sends it; the phone app says the same in a report (`emergency_notice`, below). A vox-api before 2026-12-23 ignores it.

The token is never in a response, a log line or an audit row: vox-api keeps it sealed (SECRETS_KEY) and hands it to the gateway inside the
sealed snapshot, where the active device carries `wake: "fcm"` and `push: {kind, token}`.

## What a device tells vox-api about itself (December audit, APP-2, APP-4, APP-5, APP-7)

Two requests from the device to vox-api, authenticated like a rotated push token: by the device key's signature alone, no bearer. An app that meets a
vox-api without them (404, 405) carries on: it signs out locally anyway, and keeps its reports and tries again later. So the two sides may be deployed in
either order.

| What | Body and answer |
|---|---|
| `POST /devices/v1/self/sign-out` | `{"device_id", "proof": {"t", "sig"}}`. 200 `{}`: the device is revoked as if its person had signed it out in the web app, and its push address is erased. An unknown device, one already signed out and a bad signature are the same 404 (`detail` "Not found": to the app the device is gone, as after a 200); a stale `t` is 422 `stale_proof`. The app waits a few seconds at most |
| `POST /devices/v1/self/report` | `{"device_id", "report": "<JSON text, 1 to 8000 characters>", "proof": {"t", "sig"}}`. 200 `{"emergency_address": "<the address a 911 call from this line sends, one line>" or null, "wake": "fcm" or "none"}` (`wake`: whether the gateway can wake this device now: `none` when there is no push address, or the gateway lists the device as one it can't wake; on `none` an app with Firebase makes and registers a new address, once per start, so a token FCM dropped heals within a day. Both keys may be left out). Refusals as above. Sent again when an answer was lost, so an event `id` already stored for the device counts as done |

The report is text, not an object, so that what was signed is exactly what is read. It is `{"v": 1, "platform", "app_version", "events": [...]}`, 1 to 20
events, oldest first, each `{"id", "at", "type", ...}`: `id` is `^[A-Za-z0-9-]{1,40}$`, unique per device; `at` is the phone's clock (UTC, milliseconds). An
unknown `type` or key is stored or skipped, never refused: phones update late.

| `type` | Other keys | Meaning |
|---|---|---|
| `emergency_notice` | `version` | The person read the app's 911 notice of that version and confirmed it |
| `emergency_dial` | `number` (`emergency`, `test_933`, `test_number`; never the digits), `route` (`handoff`, `voip911`), `reason` (`route()`'s), `outcome` (`dialer_opened`, `dialer_failed`, `call_placed`, `refused`), `fallback` (`true`: the dialer failed, so PhotonVox placed the call) | 911 was dialed in the app. No location, no digits, no content. "Opened" is not "connected": the app can't know |
| `ring_check` | `problems`: `[]` when calls can ring, else some of `notifications`, `channel`, `background` (these three: no sound at all), `full_screen` (locked: only a small notification), `stay_connected`, `push` (rings only while the app is open) | Whether this phone can ring, sent when it changes and once a day |

## Vectors

`vectors.json` holds:
- `keys.device` and `keys.other`: two **TEST-ONLY** P-256 keys whose private scalar is the SHA-256 of a public label. They protect nothing;
  vox-api and the gateway may refuse their public keys outright. Each has `d_hex`, `pkcs8`, `spki` (base64url), `key_sha256` and `jwk`.
- `report`: the text the report vector's `report_sha256` is of.
- `signatures`: connect (a host with a port, and one on 443), enroll, pair, push, sign_out and report, each with a valid signature (RFC 6979, deterministic), and
  negative cases: one bit flipped, the same signature DER-encoded, another key, the pair label in place of connect, another host, `r = s = 0`,
  63 bytes, another organization, another code, and for push another token, another device, another time and the enroll label. A verifier given `string` and `sig` with the named key must answer `valid`.
  One valid connect has an `r` or `s` below 2^248, left-padded with a zero byte to 32; its unpadded 63-byte form is a negative case. One
  signature in 128 is short like this, so an encoder that writes `r` and `s` in as few bytes as they need (or a DER-to-P1363 conversion that
  does not pad) passes every other vector and then fails one connect in 128.
- `base64url`, `hosts` and `codes`: inputs and the only acceptable outputs (`null` = refused).
- `callers`: a From header's user part and display name (`null`: none), and the `from` a ring carries for them (Caller ID above).

Regenerate with `~/.venvs/photonvox/bin/python contract/make_vectors.py` from the repo root; the Python suite fails while the committed files
differ from what it writes.

## Versioning and strictness

- Receivers are strict: an unknown field or type is refused, at any depth. So a sender never adds anything the receiver has not agreed to.
- New optional fields and message types stay in v1 behind a feature the gateway announces in `hello`. A device sends a v1 addition only when
  it is announced. The gateway sends a device an addition only in answer to something the device used (as `presence` follows
  `presence_watch`).
- Feature names are a pattern, not a list, so a new feature never makes an older device refuse `hello`.
- A changed or removed field is v2; the gateway then serves v1 and v2 side by side for at least one app release cycle.
- Python's `re.search` lets `$` match before a final newline, so the Python validator is slightly more lenient than Go's and ajv's on a
  trailing `\n`. The decoders that face the network (Go's `Decode`, the TypeScript guard) are not.
