# @photonvox/calling

**Status:** built in P7 (2026-12-11). The spec is [docs/A1-PLAN.md §11](../../docs/A1-PLAN.md#11-photonvoxcalling-packagescalling); §11.6
lists what the build settled. The wire contract is [contract/calling/v1](../../contract/calling/v1/README.md).

The PhotonVox app's calling engine: one TypeScript package for the browser softphone (P10), the desktop app (A2, Electron) and the mobile
apps (A3, React Native). **No runtime dependencies.**

| Entry | What | Types |
|---|---|---|
| `@photonvox/calling` (`src/core`) | the protocol guard, device signing, the signaling client, the call state machine and engine, presence, `route()` | ES2022 only: no DOM, no Node |
| `@photonvox/calling/web` (`src/web`) | the browser's adapters: WebCrypto keys, IndexedDB, WebSocket, RTCPeerConnection, the clock | with the DOM |

The web app reads both from source through aliases (D17; `web/vite.config.ts`, `web/vitest.config.ts`, `web/tsconfig.app.json`).

## How the pieces fit

```
route(dialed, device, config)  ─ handoff (A3: the phone's dialer) | refuse | voip | voip911 (an emergency call)
        │
CallingEngine ── step(call, event) → {call, effects}      call/machine.ts: pure; every (state, event) pair tested
   │      │
   │      └── MediaAdapter / Peer                          web: browserMedia (RTCPeerConnection, getUserMedia, RTCDTMFSender)
   └── SignalingClient ── Transport / Socket                web: wsTransport (WebSocket, subprotocol photonvox.calling.v1)
          ├── Signer (connect signature)                   web: webCryptoKeys / webSigner (P-256, never extractable)
          └── PresenceWatcher                              presence/watch.ts: colleagues' states and parked calls (P11)
KeyStore {device_id, gateway_url, keys, created_at}        web: IdbKeyStore (photonvox-calling / devices / <tenant_id>:<user_key>)
```

## Using it in the browser

```ts
import { BROWSER_DEVICE, COMMON_EMERGENCY, CallingEngine, SignalingClient, VERSION, enrollProof, slotOf } from '@photonvox/calling'
import { IdbKeyStore, browserMedia, randomUuid, systemClock, webCryptoKeys, wsTransport } from '@photonvox/calling/web'

const keys = webCryptoKeys()
const store = new IdbKeyStore()
const slot = slotOf(tenantId, userKey)

// Enrollment (P2's POST /tenants/{tid}/me/devices): a new key, its proof, then keep what vox-api answered.
const pair = await keys.generate()
const signer = await keys.signer(pair)
const proof = await enrollProof(signer, tenantId, userKey, Math.floor(Date.now() / 1000))
// … POST {user_key, public_key: base64url(signer.publicKeySpki()), key_alg: 'ES256', platform: 'browser', proof} → {device_id, gateway_url}
await store.put(slot, { device_id, gateway_url, keys: pair, created_at: new Date().toISOString() })

// Calling.
const client = new SignalingClient({ transport: wsTransport(), url: gateway_url, deviceId: device_id, signer, platform: 'browser', appVersion: VERSION, clock: systemClock })
// COMMON_EMERGENCY is 911 only: 112 stays out of it and is decided through RouteConfig.extensions (docs/A1-PLAN.md §11.6).
const engine = new CallingEngine({ client, media: browserMedia(), clock: systemClock, uuid: randomUuid, device: BROWSER_DEVICE,
                                   route: { emergency: COMMON_EMERGENCY, outsidePrefixes: ['9'] } })
engine.on({ calls: render, tone: play, notice: show, wipe: () => void store.remove(slot) })
client.on({ state: showConnection })
client.start()
engine.dial('9-911')  // { ok: true, call, kind: 'emergency' }: a browser always places 911 over PhotonVox (voip911)
```

**What the app must do with the events:**

| Event | Meaning |
|---|---|
| engine `wipe` | The gateway signed this device out (4410 or `signed_out`). Remove the key now: `store.remove(slot)`. It waits for any emergency call to end first. |
| client `state: not_recognized` | 4401 for 60 s. **Never a wipe** (4401 proves nothing). Offer to sign in again; `client.start()` retries. Dialing 911 retries too. |
| client `state: replaced` | A newer session of this device (another tab) took over (4409). Offer "use here", which calls `client.start()`. Dialing 911, or hanging up a 911 call, takes the line back by itself. |
| engine `notice` | `call_failed`, `media_failed` (with `what`, e.g. `microphone`), `reconnecting_media`, `hold_failed`, `resume_failed`, `transfer_failed` (the gateway acks a transfer with its result, so this carries the gateway's error and SIP status; `error: call_gone` when the transfer failed and FreeSWITCH had already hung up the call, which then ends), `park_failed`, `parked` (with `slot`, `null` when the gateway could not tell; once for each parked call: the call waits in `ending` for the park's ack, which comes after the parked leg's `bye`, and a hangup while the park is out waits for it too). `park()`, `transfer()` and `attend()` answer `not_allowed` for an emergency call. For emergency calls, which these never end: `emergency_waiting` (no session yet; it goes when one comes), `emergency_no_line` (still none after 10 s: say to call 911 from another phone, while the call keeps waiting), `no_microphone` (the call goes on without it: the PSAP cannot hear the caller but has the call-back number and address), `control_lost` (the gateway restarted: the media may still flow, but hold, transfer and park cannot work). |
| engine `tone` | `ring`, `waiting` (a call rings while another is up), `ringback`, `off`. |
| engine `calls` | Each `CallView` also carries `noMicrophone` and `controlLost` for an emergency call in those states. |

Offer ordinary calls only while `client.state` is `ready`: one dialed with no session fails at once (`call_failed`, error `offline`). 911
dialed while the client reconnects waits for the session and is sent by it, with the two notices above. 911 dialed on a client that is
replaced, not recognized or not yet started starts it. `dial()` returns `offline` for 911 only when the device is signed out or the app
stopped the client: the UI must then say to call 911 from another phone.

**Presence (P11, §11.5).** A `PresenceWatcher` beside the engine, on the same client, watches the colleagues of the device's own phone
system and the calls parked there:

```ts
const presence = new PresenceWatcher({ client, clock: systemClock })
presence.on({ presence: (v) => renderPeople(v) })   // v: {status, states: {[extension]: {extension, state, since}}, parked: [{slot, since}]}
presence.watch()      // while the People list shows: the gateway polls the engine only while someone watches
engine.pickup(v.parked[0].slot)
presence.unwatch()    // when it no longer shows
```

| `status` | Meaning |
|---|---|
| `off` | not watching (`states` empty) |
| `waiting` | watching, but no session yet or it dropped (the last `states` kept), or the watch is on its way |
| `live` | the gateway sends each change as it comes |
| `stale` | the gateway cannot read the states now (vox-agent's `live` has failed for 30 s): `states` are the last known, shown as such; changes still apply, and `live` returns when the gateway says the states are current (P6c; only from a gateway that announces `presence_stale`, which the watch then asks for) |
| `unavailable` | the gateway could not say (its engine); asked again after its `retry_after_ms`, else 2 s doubling to 60 s |
| `not_supported` | the gateway does not announce `presence`; a new session that does is asked |

A state is `available`, `ringing`, `on_call` or `offline`; an extension the gateway never named is offline (nothing is registered for it).
Every new session is asked again (the gateway forgets a watch with its session), and a change that comes before the watch's ack is applied
after the snapshot, in order.

If another tab (a newer build) upgrades the key store's IndexedDB database, `IdbKeyStore` closes it for that tab, and every later request
fails with `VersionError` until the page reloads: offer a reload.

## The rules it keeps

- **911:** `route()` is pure and synchronous, and never refuses or delays an emergency, 933 or test number (`test/route.generated.test.ts`).
  No extension vox-api accepts routes as an emergency call under `COMMON_EMERGENCY` (`test/route.test.ts`, read from vox-api's own source).
  An emergency call bypasses the call limit, is never put on hold for call waiting, and ends only on `bye`, the user's hangup or a media
  failure: not on a sign-out, a lost session, a restarted gateway, a missed `answered` or a refused microphone. Its bye is owed across a
  lost session until a session that holds the call hears it.
- **No message of a feature the gateway did not announce** is ever sent (`not_supported`).
- **No SIP credential** reaches a device; the only credential is a TURN credential inside an ICE server.
- **The connect signature binds the host of the URL stored at enrollment**, never anything the gateway says (D9).
- **Every frame in and out is checked by the contract's guard**, so the device never sends what the gateway would refuse.

## Tests

`make test-calling` (from the repo root): both type checks, `scripts/check-typed.sh`, then vitest with coverage. `src/core/emergency/**`,
`call/machine.ts`, `protocol/guard.ts`, `device/sign.ts` and `presence/watch.ts` are held to 100%; the rest to 95% (a ratchet).

| Test | What |
|---|---|
| `test/route.test.ts`, `route.generated.test.ts` | the hand table, and every extension vox-api accepts; every DeviceState enum × about 50 number forms, and 10,000 seeded random strings |
| `test/machine.test.ts` | the full state × event table, and the machine's properties on every pair |
| `test/client.test.ts` | the handshake (the contract vector's signature), acks, keepalive, reconnect, every close code |
| `test/engine.test.ts` | calls end to end inside the package, against the scripted `FakeGateway` with `FakePeer`s |
| `test/presence.test.ts` | presence: the snapshot and changes, changes before the ack, a new session, refusals and their retries, unwatch, stale states (`presence_stale`) |
| `test/sign.test.ts`, `test/web/webcrypto.test.ts` | the contract's vectors byte for byte; real WebCrypto signatures that verify |
| `test/web/idbKeyStore.test.ts`, `wsTransport.test.ts`, `browserMedia.test.ts` | the browser adapters, on fake-indexeddb and fakes of WebSocket and RTCPeerConnection |
| `test/web/e2e.gateway.test.ts` | against `vox-gateway-testbed` (P6: the gateway and a fake FreeSWITCH in one process), which `make test-calling` builds first; skipped, saying why, when the binary is missing. Presence (P11) runs with a `-colleague 202` desk phone |
