# contract/gateway/v1: vox-api → vox-gateway

**Status:** built in P1 (2026-12-11). The spec is [docs/A1-PLAN.md §6.4](../../../docs/A1-PLAN.md#64-contractgatewayv1-vox-api--vox-gateway-admin-api)
and §10.8; where this file is more exact, this file and the schemas win.

The gateway's admin API. vox-api pushes each phone system's registry (its app lines and devices) to the instance's gateway as one sealed
snapshot, and reads the gateway's revisions, status and last-seen times. Only vox-api calls it, on the management network; the gateway never
listens for it on a wildcard or public address.

## Files

| File | What |
|---|---|
| `registry.schema.json` | The plaintext snapshot (`photonvox-registry.v1`). It exists only in vox-api's memory and the gateway's: sealed on the wire and on disk |
| `envelope.schema.json` | The `PUT /v1/registry/{domain}` body at the top level; `$defs` hold the DELETE body and every answer (`put_answer`, `conflict_answer`, `error_answer`, `registry_answer`, `seen_answer`, `unwakeable_answer`) |
| `status.schema.json` | The `GET /v1/status` answer (§10.8), and `$defs/health` for `/healthz` and `/readyz` |
| `samples/<schema>[.<def>].<n>.json` | Valid documents: `registry.1.json` and `envelope.1.json` are written by `make_vectors.py` (the envelope carries `registry.1.json` sealed) |
| `invalid/*.json` | `{why, schema, def?, field, document}`: a document the schema (or its `def`) must refuse, with one thing wrong, and the field that names it |
| `semantic/<method>.<case>.json` | `{why, held?, request, status, field?, answer?}`: a request every schema accepts, what the gateway holds before it, and its answer. They test the rules across fields below; P5's `internal/registry` runs them (README "Rules across fields") |
| `vectors.json` | HKDF → AES-256-GCM sealing with a fixed nonce, the `X-PhotonVox-Signature` header, the TURN REST credential. Written by [`../../make_vectors.py`](../../make_vectors.py) |

Checked from Python (`api/tests/unit/test_gateway_contract.py`, which makes the header with `app.engine.agent.sign` itself and, where
`agent/` is beside it, checks it with vox-agent's own `verify` and `plausible`), Go (`gateway/internal/protocol/decode_test.go` for the
schemas, `vectors_test.go` for the vectors) and TypeScript (`packages/calling/test/gateway-contract.test.ts`, ajv 2020 strict, for the
schemas, samples, invalid cases and the semantic cases' schemas; `test/web/vectors.test.ts`, WebCrypto, for the vectors). The registry's
decoder in the gateway is P5's `internal/registry`, which runs against the same files.

## Signature

Every admin request carries `X-PhotonVox-Signature: t=<unix>,n=<hex nonce>,v1=<hex HMAC-SHA256(secret, "<t>.<n>.<METHOD>.<path>." + body)>`,
exactly as `app/engine/agent.sign()` makes it and `agent/vox_agent.py` `verify()`, `Replay` and `plausible()` check it: the time within ±300 s,
the nonce 16–64 lower-case hex digits and never seen before in the window, and **the header checked before the body is read**. `path` is
the request target exactly as sent (the admin API uses no query strings). An unsigned `GET /healthz` and `GET /readyz` are the only
exceptions.

## Routes

| Route | Body | Answers |
|---|---|---|
| `PUT /v1/registry/{domain}` (≤ 16 MiB) | `{instance_id, revision, sealed}` | 200 `{revision}`; 200 for an equal revision with an identical body; 409 `{current}` for a revision ≤ current (or equal with another body), where current counts a DELETE's revision too; 403 for a foreign `instance_id`; 400 when the seal does not open, the snapshot fails `registry.schema.json`, or it breaks a rule across fields (below) |
| `DELETE /v1/registry/{domain}` | `{instance_id, revision}` (`$defs/delete_body`) | 200 `{revision}`: the domain is dropped and its devices get `signed_out`. The revision must be greater than the domain's current one (409 `{current}` otherwise); 403 for a foreign `instance_id`. The gateway **keeps the revision** after the drop, on disk like a snapshot, so a later PUT at that revision or lower gets 409 and cannot bring the domain back. A DELETE of a domain the gateway does not hold is 200 and keeps the revision too |
| `GET /v1/registry` | — | `{domains: {"<domain>": revision}}` |
| `GET /v1/status` | — | `status.schema.json` |
| `GET /v1/devices/seen` | — | `{"<device_id>": "<last connected>"}`: the time now for a device connected when asked, else when its last session ended, for the devices the registry still holds. A browser that stays connected is therefore never unseen, whatever its connect time |
| `GET /v1/devices/unwakeable` | — | `{"devices": ["<device_id>", …]}` (`$defs/unwakeable_answer`; since 2026-12-22): the active devices the registry says are woken by push that the gateway cannot wake now, because the push service no longer knows their token or the gateway has no push credential. Their apps do not ring while they are closed. The gateway learns of a dead token from the first push to it, and again after its restart. An older gateway answers 404: nothing is known then |
| `GET /healthz`, `GET /readyz` | — (unsigned) | `{status: up\|ready\|not_ready, version}`; `/readyz` answers 503 with `not_ready` |

Every refusal is `{error: "<one plain sentence>"}` (`$defs/error_answer`), never echoing the body or a secret.

**Bodies and load (the gateway, P5).** Only a PUT may carry 16 MiB. A DELETE body is at most 4 KiB, and a GET carries none: send no
body at all, not `{}`. Anything over the cap gets 413 before it is read. The gateway serves at most 16 admin requests at once and
answers 503 beyond that, reading nothing. It reads and applies PUTs one at a time, so a PUT may wait for the one before it. vox-api treats a 503 like
any failure and pushes again on its next tick. A domain longer than **246** characters (the schema allows 253) gets 400 at `/domain`: the
gateway keeps each domain in a file named `<domain>.json`, written as `<domain>.json.tmp` first, and a file name holds at most 255 bytes.
vox-api's domain names are at most 200 characters.

## Sealing

- key = HKDF-SHA256(ikm = the gateway secret's UTF-8, salt = `photonvox-gateway`, info = `registry.v1`, 32 bytes);
- AES-256-GCM with a random 12-byte nonce and a 16-byte tag;
- AAD = `photonvox-registry.v1\n<instance_id>\n<domain>\n<revision>`, so a seal cannot be replayed to another instance, domain or revision;
- `sealed` = base64url (no padding) of nonce ‖ ciphertext ‖ tag; the plaintext is the snapshot's JSON in UTF-8.

The gateway tries its `secret`, then its `previous-secret` (a rotation), and stores the envelope as received: the plaintext never touches disk.

## Size

Every snapshot `registry.schema.json` accepts fits the transport, so a schema-valid push is never refused for its size:

- The PUT body is at most **16 MiB** (16,777,216 bytes; the gateway answers 413 above it), and `sealed` at most 16,777,088 characters, so a
  plaintext of up to 12,582,788 bytes fits.
- vox-api writes the plaintext as **compact JSON** (no whitespace between tokens).
- The caps are what vox-api already allows: `lines` ≤ 2000 (the phone-system document's users) and `devices` ≤ 20000 (2000 lines of at most
  10 active devices, A1-PLAN §8.2). At those caps, with every field at its longest and every character escaped as far as JSON can (a 4-byte
  character as `\uXXXX\uXXXX`), the snapshot is 9.3 MB and its PUT 12.4 MB, 11.9 MiB (`test_a_snapshot_at_the_schemas_maxima_fits_the_put_limit`).
- Tombstones share `devices` with active devices. When the two together would pass 20000, vox-api leaves out the **oldest tombstones
  first**: a device whose tombstone is gone gets 4401 instead of 4410, so it is still refused, only not told to wipe. Active devices never
  pass 20000, because a line holds at most 10. vox-api never pushes part of a snapshot.

## The snapshot

```json
{
  "schema": "photonvox-registry.v1",
  "instance_id": "…", "phone_system_id": "…", "tenant_id": "…", "domain": "a1.vox.test",
  "revision": 1765483200123, "issued_at": "2026-12-15T14:03:11.402Z",
  "status": "active",
  "lines": [{"user": "u-ada", "extension": "201", "name": "Ada Park", "ring": "everywhere", "credential": "<the SIP password>"}],
  "devices": [
    {"id": "…", "user": "u-ada", "platform": "browser", "public_key": "<SPKI base64url>", "wake": "none", "state": "active"},
    {"id": "…", "user": "u-ada", "platform": "android", "public_key": "<SPKI base64url>", "wake": "fcm",
     "push": {"kind": "fcm", "token": "<FCM registration token>"}, "state": "active"},
    {"id": "…", "user": "u-ada", "platform": "browser", "public_key": "<SPKI base64url>", "state": "signed_out", "until": "2027-01-14T00:00:00.000Z"}
  ]
}
```

| Rule | |
|---|---|
| `revision` | `max(previous + 1, unix ms)` (D3); an integer from 1 to 2^53 − 1, so JavaScript reads it exactly |
| times | RFC 3339 in UTC with milliseconds, as in the calling contract |
| `status` | `active` or `suspended` (a suspended organization's devices keep calling) |
| `lines` | only users with at least one active device (D5); `credential` is the extension's SIP password (8–128 printable ASCII), or `null` when PhotonVox holds none (the line is then unavailable). Always present |
| `devices` | an active device has `wake` (`none`, or `fcm` since A3) and no `until`; `wake: "fcm"` comes with `push: {kind: "fcm", token}` (the device's FCM registration token, `^[A-Za-z0-9_:-]{20,1000}$`) and `wake: "none"` never has `push`; a `signed_out` tombstone has `until` (30 days after revocation, so its holder can be told to wipe) and neither `wake` nor `push`. The token is secret-adjacent: the gateway holds it in memory and in the sealed file only, and never logs or prints it (a hash prefix at most) |
| `public_key` | the 91-byte **uncompressed** P-256 SubjectPublicKeyInfo in base64url: its fixed 27-byte header (`MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE`), then the point. A compressed point, another curve or any private material is refused by the form |
| `domain` | the FusionPBX domain, lower case |

## Rules across fields

JSON Schema cannot say that ids are unique or that two documents agree, so the gateway (P5's `internal/registry`) checks these after the
schema and refuses a snapshot that breaks one with **400**. vox-api's `registry.build` (P3) never makes such a snapshot.

| Rule | |
|---|---|
| The snapshot matches its request | its `instance_id` and `revision` equal the envelope's, and its `domain` equals the URL's (the AAD binds the same three, so a mismatch means vox-api sealed the wrong snapshot) |
| Device ids are unique | within the snapshot, tombstones included, and across the gateway: no other domain it holds has the id (its index is `device_id → (domain, device)`). A deleted domain's devices are free again |
| Public keys are unique | within the snapshot (vox-api's `key_sha256` is unique everywhere) |
| Lines are unique | no two lines share a `user` or an `extension` |
| Lines are exactly the users with an active device | every active device's `user` has a line, and every line's `user` has an active device (D5); a tombstone needs no line |

The gateway checks a request in this order, and answers the first failure: the signature (401), the size (413), `instance_id` (403), the
revision (409), the seal (400), the schemas (400), then the rules above (400): the snapshot against its request (`instance_id`, `domain`,
`revision`), uniqueness within it (device ids, public keys, line users, extensions), active devices against lines and lines against active
devices, and last the device ids other domains hold. The `semantic/` cases assume a gateway
configured with the sample's `instance_id`; each names the field it is refused for, as a JSON pointer into `request`
(`/snapshot/devices/3/id`, `/revision`). `api/tests/unit/test_gateway_contract.py` `judge()` is a reference that answers every case.

## Status

`status.schema.json` is §10.8: version, start time, instance, draining; registry counts, `stale` and `last_admin_contact` (`null` until the
first signed admin request); the FreeSWITCH link and its registrations; sessions; calls; the last 5 minutes' security counters; TURN
credentials issued; the certificate's `not_after`; presence watchers and `last_poll_ok` (the last good poll of any phone system, all
together; `null` until a poll succeeds; one phone system whose polls fail beside others that succeed shows only in the gateway's
`presence_poll_failed` log line, and once its states are 30 s old in its `presence_stale` line, which name it; the devices that watch it
are told so, A1-PLAN P6c); and, since A3, an optional `push` block (`enabled`, `sent`, `canceled`, `failed`, `retried`, `invalid_tokens`, `claimed`, `unclaimed`: the
push path's counts since the start, [A3-PUSH.md](../../../docs/A3-PUSH.md)). Counters only: never a secret, a number, an address, a key or a token.
`/run/vox-gateway/status.json` holds the same.

## Vectors

`vectors.json` holds (every secret is a public TEST-ONLY string of 32 characters or more; none may be configured anywhere):
- `hkdf`: the parameters and the derived keys for the current and previous secrets;
- `seal`: the snapshot (`samples/registry.1.json`, compact JSON) sealed with a fixed nonce; `opens`: a seal under the previous secret;
  `refused`: another domain, revision or instance in the AAD, one bit flipped in the ciphertext, another secret;
- `signatures`: a `PUT` with the envelope sample as its body, and a `GET` with an empty body; `implausible` and `plausible`: headers judged
  before the body is read (301 s old or ahead, a 15-digit or upper-case nonce, no `v1`, a time that is not a number, empty; 300 s either
  way passes);
- `turn`: a TURN REST credential: username `<now + ttl>:<8 random hex>`, credential base64 (with padding) of HMAC-SHA1(turn secret, username),
  TTL 4 h.

Regenerate with `~/.venvs/photonvox/bin/python contract/make_vectors.py` from the repo root.
