# PhotonVox for Android (A3, native Android first)

**Status:** M0, the skeleton and the native-module contract (branch `a3/m0`, 2026-12-20). **Why now:** Connor wants a native Android
softphone he can demo, sideloaded as an APK, before the store accounts (GATE A3a) exist. This file is the scope, the layout and the
contract that four lanes then build on in parallel. The design it implements is [ARCHITECTURE §18a](ARCHITECTURE.md#18a-the-photonvox-app-phase-a)
(decisions 20-28), BUILD-GUIDE "A3: mobile, with push", [A1-PLAN §7](A1-PLAN.md#7-device-identity-and-enrollment) (device identity, pairing),
§11 (`@photonvox/calling`) and §6 (the wire contract). iOS is not started: `apps/mobile` has no `ios/`.

## 1. Scope of the demo

**Works without Firebase** (everything the demo needs; nothing here needs a Google account):

| Area | What |
|---|---|
| Pairing | Scan or type an admin's code (`https://<web origin>/pair#<CODE>`; only the configured web origin is accepted); `POST /devices/v1/pair` with the device key's proof (A1-PLAN §7.3). The key is made in the Android Keystore (`PVKeystore`) and never leaves it |
| Connected | While the app is open, **or while the foreground service keeps the socket up** ("stay connected" demo mode, below) |
| Calls | Place and receive calls through the system **Telecom** framework (self-managed `ConnectionService`): the incoming-call notification with a full-screen intent on the lock screen, audio focus, Bluetooth, the system's call arbitration |
| In a call | Hold, mute, speaker/earpiece/Bluetooth, DTMF, blind and attended transfer, park and pick up, call waiting (the engine's rules) |
| People | The People list and presence (`PresenceWatcher`, A1-PLAN §11.5), the parked-call picker |
| 911 | `route()` decides. On a phone with service: `PVDevice.openDialer('911')` (ACTION_DIAL, one tap; never ACTION_CALL). Over PhotonVox only where `route()` says `voip911` (no cellular). Real 911 is never dialed in a demo |

**"Stay connected" demo mode.** Without push, a phone that is not running the app cannot ring. The demo's answer: the user turns on "Stay
connected" while the app is on screen; the app starts the foreground service (`PVForeground`, types `microphone|phoneCall`, an ongoing
notification), which keeps the process and the signaling socket alive with the screen off, so calls ring through Telecom as if pushed.
Android 14+ lets a `microphone` service start only from a visible app, so it is started from that toggle, never from the background. Limits
to tell the audience: the user swiping the app away, a battery saver or an aggressive OEM can still end the process (the demo phone gets
the battery-optimization exemption), and the battery cost is real. This mode is a demo bridge, not the product's idle model (ARCHITECTURE
§18a: no standing connection at rest).

**Needs Firebase** (inert until `google-services.json` and the FCM service account arrive, section 8): waking the app from the **killed**
state with an FCM high-priority data message (decision 22), the gateway's push path to this device, and the token's registration. The lanes
build all of it inert: `PVPush.getToken()` answers `null`, nothing is emitted, nothing throws. Dropping the file in and rebuilding switches
it on; no code changes.

**Not in the demo:** PhotonID sign-in (PKCE, app link), voicemail, history sync, contacts, branding, the 911 location work of A4 part 2, the
release-build checks, the Play listing.

## 2. Layout

```
apps/mobile/
  package.json, package-lock.json     React Native 0.88.1, react 19.3.0, react-native-webrtc 155.0.2, every version pinned exactly
  tsconfig.json                       strict; paths: '@photonvox/calling' -> ../../packages/calling/src/core/index.ts
  metro.config.js, jest.config.js     the same alias; Metro watches packages/calling/src; '/web' is deliberately not aliased
  App.tsx, index.js                   the app: native bundle -> CallingHub -> screens (lane J, section 9)
  src/calling, media, pairing, ui     the hub over the engine, the react-native-webrtc adapter, pairing, shared UI
  src/config.ts                       build defaults (BuildConfig) overridden by developer settings (PVSecureStore)
  src/selftest.ts, src/screens/       the module self test (Settings > Run diagnostics); the screens
  src/native/                         THE CONTRACT: contract.ts, events.ts, registry.ts, fakes.ts, adapters.ts, index.ts
  __tests__/                          Jest: the contract-drift test, adapters, config, App, the Android project's facts
  android/                            the Gradle project (AGP 9, Gradle 9.4.1, Kotlin 2.2, Hermes, new architecture)
    app/src/main/java/com/photonind/vox/
      MainApplication.kt, MainActivity.kt
      modules/                        PV*Module.kt (the seven stubs), PhotonVoxPackage.kt, PVEvents.kt, NotImplemented.kt
      telecom/                        PhotonConnectionService.kt, PhotonForegroundService.kt (skeletons: refuse / stop at once)
      push/                           PushEvents.kt
    app/src/firebase/ | nofirebase/   PhotonMessagingService.kt, the one source set Gradle picks
    app/src/debug/                    cleartext network security config (debug builds only)
    app/src/test/                     Robolectric JVM tests (StubModulesTest)
```

`@photonvox/calling` is read from `../../packages/calling/src/core` (no DOM, no Node, no runtime dependencies; it compiles under the
app's strict config unchanged). `packages/calling` gains **no** dependency and no file from M0. The browser adapters in `src/web` are not
used: `adapters.ts` (below) fills the same `Transport` and `KeyMaker`/`KeyStore` interfaces for this platform, and the media lane writes a
`MediaAdapter` over `react-native-webrtc`.

**Lanes (suggested split; the contract is what binds them):** (1) identity and signaling: `PVKeystore`, `PVSecureStore`, `PVSocket`, pairing
and the connect; (2) calls: `PVTelecom`, `PVForeground`, the incoming-call UI; (3) media: the `react-native-webrtc` `MediaAdapter`, DTMF,
audio routes with Telecom; (4) UI and push: People, dialer, call screen, `PVPush`, `PVDevice` and the 911 handoff. A lane replaces its
Kotlin stubs' bodies and keeps names, argument lists and event names; it changes `contract.ts` only together with the Kotlin and this file.

## 3. The JS <-> Kotlin contract

Classic native modules (`ReactContextBaseJavaModule`, `@ReactMethod` with a `Promise`), registered by `PhotonVoxPackage` (a
`BaseReactPackage`; the new architecture's interop layer loads them). Kotlin is in `modules/<Name>Module.kt`; TypeScript is
`src/native/contract.ts`. **Binary data crosses as base64url, no padding.** Errors reject with a string `code`; a stub's is
`not_implemented`. Events are emitted by Kotlin through `RCTDeviceEventEmitter` as `"<Module>.<event>"` (`PVEvents.emit`) and read through
`typedEvents` (a typed wrapper over `NativeEventEmitter`; `events.PVSocket.on('message', cb)` returns an unsubscribe). Every module also
has no-op `addListener(eventName)` and `removeListeners(count)` so `NativeEventEmitter` is satisfied.

### PVKeystore: device keys (Android Keystore)

P-256, non-extractable, StrongBox when the phone has it else the TEE, never exported. Kotlin converts the Keystore's DER signature to P1363.

```ts
ensureKey(alias: string): Promise<{ publicKeySpki: Base64Url }>   // the 91-byte uncompressed P-256 SPKI; idempotent
sign(alias: string, dataBase64Url: Base64Url): Promise<Base64Url> // ECDSA P-256 / SHA-256, IEEE P1363 r||s, 64 bytes; rejects 'no_key'
hasKey(alias: string): Promise<boolean>
deleteKey(alias: string): Promise<void>                           // also when there is none
```
Kotlin: `ensureKey(alias: String, promise)`, `sign(alias: String, dataBase64Url: String, promise)`, `hasKey(alias: String, promise)`,
`deleteKey(alias: String, promise)`. `adapters.ts` `keystoreKeyMaker(keystore)` is the calling package's `KeyMaker<string>` (the key is its
alias); `deviceKeyStore(secureStore, keystore)` is its `KeyStore<string>`, whose `remove` is the wipe (record and key).

### PVSecureStore: small strings, encrypted at rest

```ts
get(key: string): Promise<string | null>
set(key: string, value: string): Promise<void>
remove(key: string): Promise<void>
clear(): Promise<void>
```
`SECURE_KEYS`: `device_id`, `tenant_id`, `user_key`, `api_origin`, `gateway_url`, `pin`, `gateway_pins` (developer settings). Never the
private key. Kotlin: `get(key: String, promise)`, `set(key: String, value: String, promise)`, `remove(key: String, promise)`, `clear(promise)`.

### PVSocket: the signaling client's pinned WebSocket

```ts
open(url: string, subprotocols: string[], spkiPinsBase64: string[], headers: Record<string, string>): Promise<number /* socketId */>
send(socketId: number, text: string): Promise<void>                     // rejects 'not_open'
close(socketId: number, code: number, reason: string): Promise<void>    // also for an unknown or closed id
```
Events: `open {socketId, protocol}`, `message {socketId, text}`, `close {socketId, code, reason}`, `error {socketId, message}`.
`open()` resolves at once with the id, before the handshake; the outcome is an `open` event, or `error` then `close` 1006. Events can beat
the promise to JS, so a listener keeps events for ids it does not know yet (`pvSocketTransport` does). **TLS:** no pins means normal
verification (system roots, host name). With pins (standard base64 SHA-256 of a certificate's SPKI, OkHttp's `sha256/` form) the handshake
succeeds only if some certificate in the server's chain matches one; roots and host name are then not consulted (the staging gateway is
self-signed; the connect signature binds the host, A1-PLAN D9). Kotlin: `open(url: String, subprotocols: ReadableArray, spkiPinsBase64:
ReadableArray, headers: ReadableMap, promise)`, `send(socketId: Double, text: String, promise)`, `close(socketId: Double, code: Double,
reason: String, promise)`. `pvSocketTransport(socket, events, {spkiPinsBase64, headers})` is the calling package's `Transport`.

### PVTelecom: self-managed Telecom

```ts
registerPhoneAccount(): Promise<void>
reportIncomingCall(call: {callId: string, number: string, name: string}): Promise<void>   // incoming notification, full-screen intent
startOutgoingCall(call: {callId: string, number: string, name: string}): Promise<void>
setActive(callId: string): Promise<void>
setHeld(callId: string): Promise<void>
endCall(callId: string, reason: 'local'|'remote'|'rejected'|'missed'|'answered_elsewhere'|'error'): Promise<void>
setMuted(muted: boolean): Promise<void>
setAudioRoute(route: 'earpiece'|'speaker'|'bluetooth'): Promise<void>                      // rejects 'route_unavailable'
getAudioRoutes(): Promise<{current: AudioRoute, available: AudioRoute[]}>
requestPermissions(): Promise<{microphone, notifications, fullScreenIntent, phoneState: 'granted'|'denied'}>
```
Events: `answer {callId}`, `reject {callId}`, `disconnect {callId}`, `hold {callId}`, `unhold {callId}`, `mute {muted}`,
`audioRoute {current, available}`. For a self-managed account Telecom draws no UI: it hands the app the incoming-call notification, and the
app's `MainActivity` (`showWhenLocked`, `turnScreenOn`) is its full-screen intent. `requestPermissions()` asks for the microphone,
POST_NOTIFICATIONS and READ_PHONE_STATE; the full-screen-intent access (Android 14+) has no dialog, so it opens the settings page and reads
`'denied'` until the next call. Kotlin: `registerPhoneAccount(promise)`, `reportIncomingCall(call: ReadableMap, promise)`,
`startOutgoingCall(call: ReadableMap, promise)`, `setActive(callId: String, promise)`, `setHeld(callId: String, promise)`,
`endCall(callId: String, reason: String, promise)`, `setMuted(muted: Boolean, promise)`, `setAudioRoute(route: String, promise)`,
`getAudioRoutes(promise)`, `requestPermissions(promise)`.

### PVForeground: the foreground service

```ts
start(options: {title: string, text: string}): Promise<void>   // types microphone|phoneCall; idempotent (updates the notification)
stop(): Promise<void>                                          // also when not running
```
Kotlin: `start(options: ReadableMap, promise)`, `stop(promise)`. The service is `telecom/PhotonForegroundService`.

### PVDevice: the phone, and what `route()` needs

```ts
getCellularState(): Promise<{hasTelephony: boolean, serviceState: 'in_service'|'emergency_only'|'out_of_service'|'power_off',
                             airplaneMode: boolean, simState: 'absent'|'locked'|'ready'|'network_locked'|'unknown'}>
isEmergencyNumber(number: string): Promise<boolean>   // TelephonyManager (API 29+); false below it or when the system will not say
openDialer(number: string): Promise<void>             // ACTION_DIAL only, never ACTION_CALL
getModel(): Promise<string>
getOsVersion(): Promise<string>
getAppVersion(): Promise<string>
```
Kotlin: `getCellularState(promise)`, `isEmergencyNumber(number: String, promise)`, `openDialer(number: String, promise)`, `getModel(promise)`,
`getOsVersion(promise)`, `getAppVersion(promise)`. **Constants** (the one exception to "every call is a Promise"): `NativeModules.PVDevice.buildConfig`
is `{apiOrigin, gatewayUrl, gatewaySpkiPins: string[], firebaseConfigured, debug, versionName, versionCode}` from BuildConfig, and works in
the M0 stub. `adapters.ts` `routeDeviceState(cell, osSaysEmergency?)` makes the calling package's `DeviceState` (`power_off` reads `radio_off`;
an unknown SIM reads `absent`, which never blocks a handoff).

### PVPush: FCM

```ts
getToken(): Promise<string | null>   // null when Firebase is not configured in this build (and never an error for that)
```
Events: `token {token}`, `message {data: Record<string, string>}`. Kotlin: `getToken(promise)`; `push/PushEvents.sink` is where
`PhotonMessagingService` hands tokens and messages (the `firebase` source set; the `nofirebase` one is an empty service).

### Configuration (`src/config.ts`)

`loadConfig(build, store)`: the build's `apiOrigin`, `gatewayUrl`, `gatewaySpkiPins` (Gradle properties `photonvox.apiOrigin`,
`photonvox.gatewayUrl`, `photonvox.gatewaySpkiPins`, comma-separated) overridden by a non-empty developer setting in `PVSecureStore`. An
empty property means "not set", never a guessed default.

## 4. Build configuration

- `applicationId` and namespace `com.photonind.vox`; label PhotonVox; `minSdk` 26; `compileSdk` 37, `targetSdk` 37 (`-PpvTargetSdk=36` is
  the fallback if 37's behavior changes bite on a device); Hermes; new architecture (React Native 0.88 has no other); only `arm64-v8a`
  (`-PreactNativeArchitectures=arm64-v8a,x86_64` adds an emulator).
- **Firebase** is applied only when `apps/mobile/android/app/google-services.json` exists (git-ignored): the google-services plugin, the
  Firebase BoM 35.2.0 and `firebase-messaging`, `BuildConfig.FIREBASE_CONFIGURED`, and the `firebase` source set. Without it none of that
  is in the build and nothing crashes.
- **Cleartext HTTP** (a dev vox-api on a LAN address) is allowed by `src/debug/` only (a network security config and
  `usesCleartextTraffic`). `src/main` says `usesCleartextTraffic="false"` and has no network security config; a Jest test pins that.
- **Debug builds embed the JS bundle** (no Metro needed on the phone); `-PpvDevServer` builds the usual Metro-loading debug app.
- Signing: the committed standard `debug.keystore` signs debug builds, so a new APK upgrades the last one in place. The release build is
  signed with it too until the upload/release key exists (GATE A3a).
- Permissions (the Firebase variant was built once with a made-up `google-services.json` to prove it compiles; the real file has not been
  seen): INTERNET, ACCESS_NETWORK_STATE, WAKE_LOCK, VIBRATE, RECORD_AUDIO, MODIFY_AUDIO_SETTINGS, BLUETOOTH_CONNECT, MANAGE_OWN_CALLS,
  POST_NOTIFICATIONS, USE_FULL_SCREEN_INTENT, READ_PHONE_STATE, FOREGROUND_SERVICE (+ `_MICROPHONE`, `_PHONE_CALL`). **No CALL_PHONE.**
  `telephony`, `microphone` and `camera` features are `required="false"` (tablets install it). React Native adds SYSTEM_ALERT_WINDOW and
  ACCESS_LOCAL_NETWORK (Android 17's local-network access, for a LAN dev server) to **debug builds only**; the release APK has neither.

## 5. Tests without an emulator

There is no emulator and no `/dev/kvm` here: nothing runs on a device until Connor's phone. So:

| Layer | What | Where |
|---|---|---|
| Types | `tsc --noEmit`, strict, over the app and the calling core | `npm run typecheck` |
| Jest | the fakes (`fakes.ts`: every module, with WebCrypto signing), `adapters.ts` (key maker, key store, transport, `routeDeviceState`), config, `App` over the fakes and over `stubNative()` (every module says `not_implemented`, the app still renders), and **contract-drift**: contract.ts against the Kotlin sources (module names, `@ReactMethod` names and `Promise` argument, events, registration) and against this file | `npm test` |
| JVM | Gradle `testDebugUnitTest` with Robolectric: the package registers the seven modules; every `@ReactMethod` of every stub rejects `not_implemented`; PVDevice's constants | `android/app/src/test/` |
| Build | `assembleDebug`: Kotlin compiles, manifests merge, the Metro bundle is built and compiled by Hermes, the APK packs | `make test-mobile` |
| Not provable here | a call on a phone, Telecom, the Keystore's StrongBox path, pinning against the real gateway, push | GATE A3 on real devices (BUILD-GUIDE A3 "Done when") |

A lane proves its Kotlin the same way: logic that does not need a framework (DER to P1363, the pin match, the audio-route mapping) goes in
plain classes with JUnit tests; the module is thin glue. Call flows are proven in JS with `fakes.ts` driving `CallingEngine`.

`make test-mobile` (repo root): `npm ci` if needed, `tsc --noEmit`, `jest`, then `./gradlew assembleDebug testDebugUnitTest` when
`apps/mobile/scripts/toolchain.sh` finds JDK 21 (`$JAVA_HOME` or `~/opt/jdk21`) and an Android SDK with platform 37 (`$ANDROID_HOME` or
`~/opt/android-sdk`; the runner's `/opt/android-sdk` has neither platform 37 nor a writable NDK folder), else it says it skipped them. It tries Gradle `--offline` first and goes online only if that fails,
so it works without a network after the first run. `scripts/test-all.sh` calls it.

## 6. Building and sideloading the APK

```bash
export JAVA_HOME=~/opt/jdk21 ANDROID_HOME=~/opt/android-sdk PATH=~/opt/node24/bin:$PATH
cd apps/mobile && npm ci
cd android && ./gradlew assembleDebug \
  -Pphotonvox.apiOrigin=https://api.example -Pphotonvox.gatewayUrl=wss://gw.example/v1/device -Pphotonvox.gatewaySpkiPins=<base64>
# -> apps/mobile/android/app/build/outputs/apk/debug/app-debug.apk
```
Install: copy the APK to the phone (or `adb install -r`), allow "install unknown apps" for the app that opens it, open PhotonVox. On
first run grant microphone and notifications, "use full-screen notifications", and exempt PhotonVox from battery optimization. The demo
values can also be typed on the phone in Developer settings. The first build downloads Gradle, the NDK (27.1), React Native's and
react-native-webrtc's artifacts (a few GB); later builds are quick and work offline. Pin for the self-signed staging gateway:
`openssl s_client -connect <host>:443 </dev/null | openssl x509 -pubkey -noout | openssl pkey -pubin -outform der | openssl dgst -sha256 -binary | base64`.

## 7. Rules for every lane

Work on your own branch; do not edit `docs/BUILD-LOG.md`; keep `make test-mobile` and `make test-calling` green; no runtime dependency in
`packages/calling`; never log or display a key, signature, token or code; 911 is never delayed, refused or sent over ACTION_CALL (`route()`
decides, `openDialer` hands off); every new native method goes into contract.ts, the Kotlin stub, `fakes.ts` and this file together.

## 8. GATE A3a: what Connor provides

Nothing blocks the demo on Firebase or the stores. For **the demo** Connor needs to give:

1. **The staging values:** vox-api origin, the gateway's WSS URL and its certificate's SPKI pin (command in section 6), and a **pairing
   code** from the staging web app for a phone user linked to a person, on an instance that has a gateway (CT 610 is).
2. **A phone:** Android 8.0 or newer (14 or newer is the case we design for), "install unknown apps" allowed, a SIM or not, on a network that
   reaches the gateway.
3. **A decision:** `targetSdk` 37 (as built) or 36 (the conservative fallback) for the demo APK.

To **switch on ringing a killed app** (BUILD-GUIDE A3 and ARCHITECTURE decision 22), and later to ship:

4. **A Firebase project** with an Android app `com.photonind.vox` (add the debug keystore's SHA-1); its `google-services.json` goes into
   `apps/mobile/android/app/` (never committed).
5. **The FCM service account** (HTTP v1 key) for the gateway hosts: a secret in `~/keys`, Bitwarden and one other place, never in the repo.
6. **Google Play Console** as an organization (Photon's legal entity and D-U-N-S, question 13) and the **upload key**, held like
   PhotonBoard's (`~/keys`, mode 600, never printed), for the internal-test track; the `release` build then gets its own signing config.
7. Later, with A4: the test emergency number (GATE A4b), and the release-build check that no test number is in a release bundle.

## 9. The app (lane J, as built)

**Layers.** `App.tsx` makes the native bundle (`realNative()`), one `CallingHub` over it (`src/calling/createHub.ts`) and `AppShell`. The hub
(`src/calling/hub.ts`, the twin of `web/src/calling/hub.ts`) is kept outside React and read through `snapshot()/subscribe()`. It owns the
`SignalingClient`, `CallingEngine` and `PresenceWatcher` (platform `android`, `pvSocketTransport`, `keystoreKeyMaker`/`deviceKeyStore`), the
Telecom bridge, `route()` on every dial, the wipe and "Stay connected". `src/media/rnMedia.ts` is the `MediaAdapter` over react-native-webrtc
(audio only; `bundlePolicy: 'balanced'` and `rtcpMuxPolicy: 'require'` as learned on staging; `MediaFailure` with `what` as browserMedia's; the
microphone through `PVTelecom.requestPermissions` first; audio routes are PVTelecom's, never the WebRTC session's). react-native-webrtc 155 has
no RTCDTMFSender, so `insertDTMF` is false and the engine sends the gateway's `dtmf` message.

**Telecom <-> engine.** Engine ring -> `reportIncomingCall`; outgoing -> `startOutgoingCall`; answered -> `setActive`; held -> `setHeld`; ended ->
`endCall` with the reason (`telecomReason`). System `answer`/`reject`/`disconnect`/`hold`/`unhold`/`mute` -> engine answer/decline/hangup/hold/
resume/mute; `audioRoute` -> the call screen. Telecom refusing to ring declines the call as busy. All native calls go through one queue, in order.

**911.** Every dial reads `PVDevice.getCellularState` and `isEmergencyNumber` (each bounded to 1 s; on a failure, a phone with service) and runs
`route()`. `handoff` calls `PVDevice.openDialer` and nothing else: not the engine, Telecom, the permission prompt or the gateway (tests assert no
frame, no id, no peer). `voip911` (no radio or no service) goes to the engine at once. Nothing waits on a permission: the hub's own microphone check
is skipped, and `requestMicrophone` (what the media adapter calls before `getUserMedia`) never opens the Telecom permission flow while an
emergency call is up. A microphone that is not already allowed answers `false`, the engine places the call receive-only and tells the person
(`no_microphone`). Tested with the real `rnMedia` wired to the hub (`__tests__/hub.test.ts`), not only with `FakeMedia`. **Telecom is told an
emergency call as `number: 'emergency'`, name `Emergency call over PhotonVox`, never `911`**: `TelecomManager.placeCall` on a `tel:` address that
is an emergency number goes to the phone's own emergency path, not the self-managed account (the Kotlin lane must not undo it; open issue 2). A
blind transfer's target goes through `route()` like a dial (`hub.transfer` is async): an emergency number is never sent to the gateway as a
transfer target. A call back never opens the dialer (`dial(n, {handoff: false})` refuses first). Sign out is refused while an emergency call is
up (`signOut()` answers `false`; Settings says why). Recents never offers a call back for an emergency call. The test emergency number is a
`RouteConfig.testNumber` only when `debug` is true (`routeConfig()`); nothing sets one yet.

**Pairing.** The Pair screen takes a code (`ABCD-2345`), the web link (`https://<web origin>/pair#CODE`, any https origin: vox-api checks the code,
and the link's own host is never used) or the app link. **The app link reaches the app as a VIEW intent only once the manifest has a
`photonvox://pair` filter, which it does not have yet (open issue 1)**; until then pairing is by typing or pasting (a pasted app link works). A
QR code carries the same link:

    photonvox://pair?c=CODE&a=API_ORIGIN&g=GATEWAY_URL&p=SPKI_PIN        values percent-encoded; only c is required

**A link is outside input and decides nothing by itself.** It is put in the field, the screen says which server the code would go to ("This pairs
the phone with ..."), and nothing is sent until the person taps Pair (a paired phone shows the link's server in Settings before "Use the link"
signs out). In a **release build** `a` (and with it `p`) is honored only when it is the origin the build or the developer settings already name,
else the link is refused ("names a different server"; `pairDevice` re-checks it, and an unusable link never offers to sign out); a **debug build**
honors `a`, `g` and `p` freely, for a demo or dev stack. A demo build therefore needs `-Pphotonvox.apiOrigin` (or Developer settings) for a typed
code, and the gateway pin comes from the build or from a link.

`a` is vox-api's origin (https; http only in debug builds; in a release build it must equal the configured one), `g` the gateway's wss URL (honored in **debug builds only**; a release build dials
the gateway vox-api names, D9), `p` the gateway certificate's base64 SHA-256 SPKI pin. The app makes a Keystore key (`pv-device-...`), signs the
pair string, `POST {origin}/devices/v1/pair` `{code, public_key, key_alg: 'ES256', platform: 'android', model, app_version, label, proof: {t, sig}}`
and keeps the answer `{device_id, tenant_id, gateway_url, line}`: `device_id`, `tenant_id`, `user_key`, `api_origin`, `gateway_url`, `pin` in
PVSecureStore (SECURE_KEYS), the device record `device:<tenant>:<user>` (alias), and `line` and `stay_connected`. Any failure deletes the key again.
Sign out, a gateway `signed_out` (4410) and a lost key wipe: every call ended, Telecom told, session stopped, `deleteKey`, the record, `PVSecureStore.clear()`,
`PVForeground.stop()`. 4401 is never a wipe ("not recognized", Try again); 4409 offers "Use it here".

**System bars.** The app draws edge to edge (`edgeToEdgeEnabled`, and Android 15+ enforces it). React Native's `SafeAreaView` is a plain View on
Android, so `react-native-safe-area-context` (below) measures the insets and `AppShell` applies them: the frame pads the status bar and cutout at
the top and the sides; the tab bar adds the navigation bar's height to its own padding; the screens without a tab bar (call, Pair) pad the bottom
instead. The screens carry no status-bar padding of their own. Jest checks the padding with injected metrics; how it looks on a 3-button or gesture
phone is for the phone.

**Screens** (system light/dark, 56 dp targets): Pair (+ an emergency button that only opens the dialer); Dialer (keypad, number field, parked-call
picker); the call screen (answer/decline, mute, Phone/Speaker/Bluetooth, hold, DTMF pad, blind and attended transfer, park, add call, hang up,
timer, line label, the engine's notices, urgent ones for emergency calls); Recents (this session's calls, call back); People (presence by
extension: names need a PhotonID token the device does not have); Settings (account, Stay connected, microphone, server fields, version, diagnostics,
sign out). Paste is the text field's long-press (no clipboard module). **Stay connected:** `PVForeground.start/stop`; the client stays up in the
background (otherwise it rests when the app is hidden and no call is up) and a network change drops the socket so it reconnects at once (NetInfo).

**Dependencies added** (versions at least two weeks old): `@testing-library/react-native` 13.3.3 (dev; 14 needs a new renderer package) and
`@react-native-community/netinfo` 12.0.1 (a native module, autolinked; its absence only slows network-change detection) and
`react-native-safe-area-context` 5.9.1 (a native view, autolinked; the system-bar insets above; Jest uses the library's own mock, `jest.setup.js`).

**Open issues for the lead and the other lanes** (J cannot fix them in its files):

1. **App link:** `AndroidManifest.xml` needs a VIEW/BROWSABLE intent filter for scheme `photonvox`, host `pair` on `MainActivity` (`launchMode`
   `singleTask` is set). Until then `Linking` never delivers a pairing link and a QR code does nothing.
2. **Kotlin, blocking integration check:** `PVTelecom.startOutgoingCall` receives `number: 'emergency'` for a voip911 call. It must register the
   connection without `placeCall` on a `tel:` emergency number, and must not look the label up as a phone number. Check on a phone with no SIM.
3. **Ringback and ringtone:** `hub.tone` is published but nothing plays it (no audio asset or player in J's files): a call whose far end sends no
   early media rings silently. The media or Telecom lane would play a short tone. Confirm early media on staging.
4. **Permissions:** `requestPermissions()` can open the full-screen-intent settings page; the hub asks only when the microphone is not allowed (and
   never during an emergency call). Grant everything once on first run (Settings, "Allow the microphone") before a demo.
5. **DTMF:** react-native-webrtc 155 has no `RTCDTMFSender`, so digits go as the gateway's `dtmf` message and need the gateway to announce the
   feature. Confirm on staging.
6. **Paste:** there is no paste button (no clipboard module in the tree); the text fields' long-press pastes.
