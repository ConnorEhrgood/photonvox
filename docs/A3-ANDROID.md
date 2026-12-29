# PhotonVox for Android (A3, native Android first)

**Status:** built and integrated (branch `a3/int`, 2026-12-20): the skeleton and contract (M0), the seven Kotlin modules (section 9), the pairing link (10), the app (11), the push path (A3-PUSH.md) and the integration fixes (12). **Why now:** Connor wants a native Android
softphone he can demo, sideloaded as an APK, before the store accounts (GATE A3a) exist. This file is the scope, the layout and the
contract that four lanes then build on in parallel. The design it implements is [ARCHITECTURE §18a](ARCHITECTURE.md#18a-the-photonvox-app-phase-a)
(decisions 20-28), BUILD-GUIDE "A3: mobile, with push", [A1-PLAN §7](A1-PLAN.md#7-device-identity-and-enrollment) (device identity, pairing),
§11 (`@photonvox/calling`) and §6 (the wire contract). iOS is not started: `apps/mobile` has no `ios/`.

## 1. Scope of the demo

**Works without Firebase** (everything the demo needs; nothing here needs a Google account):

| Area | What |
|---|---|
| Pairing | Scan the admin's QR code or open its link (`photonvox://pair?...`, section 10), or type the code (the web link `https://<web origin>/pair#<CODE>` also works, from any https host: only its code is used and vox-api checks it); `POST /devices/v1/pair` with the device key's proof (A1-PLAN §7.3). The key is made in the Android Keystore (`PVKeystore`) and never leaves it |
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
it on; no code changes. The gateway and vox-api side is built (lane G, [A3-PUSH.md](A3-PUSH.md)); its message is under PVPush below.

**Not in the demo:** PhotonID sign-in (PKCE, app link), voicemail, history sync, contacts, a resale partner's brand in the app (prepared
only: section 11, "The look"), the 911 location work of A4 part 2, the release-build checks, the Play listing.

## 2. Layout

```
apps/mobile/
  package.json, package-lock.json     React Native 0.88.1, react 19.3.0, react-native-webrtc 155.0.2, every version pinned exactly
  tsconfig.json                       strict; paths: '@photonvox/calling' -> ../../packages/calling/src/core/index.ts
  metro.config.js, jest.config.js     the same alias; Metro watches packages/calling/src; '/web' is deliberately not aliased
  App.tsx, index.js                   the app: native bundle -> CallingHub -> screens (lane J, section 11)
  src/calling, media, pairing, ui     the hub over the engine, the react-native-webrtc adapter, pairing, shared UI (kit, tokens, icons, brand: section 11)
  src/config.ts                       build defaults (BuildConfig) overridden by developer settings (PVSecureStore)
  src/selftest.ts, src/screens/       the module self test (Settings > Run diagnostics); the screens
  src/native/                         THE CONTRACT: contract.ts, events.ts, registry.ts, fakes.ts, adapters.ts, index.ts
  __tests__/                          Jest: the contract-drift test, adapters, config, App, the Android project's facts
  android/                            the Gradle project (AGP 9, Gradle 9.4.1, Kotlin 2.2, Hermes, new architecture)
    app/src/main/java/com/photonind/vox/
      MainApplication.kt, MainActivity.kt
      modules/                        PV*Module.kt (the seven bridges), PhotonVoxPackage.kt, PVEvents.kt, EventHub.kt, Payloads.kt
      keystore/ secure/ socket/ device/ the modules' logic as plain classes (DER to P1363, AES-GCM, pinning, cellular mapping)
      telecom/ push/                  the ConnectionService, Connection, controller, foreground service; the FCM service, push handler
    app/src/firebase/ | nofirebase/   PhotonMessagingService.kt, the one source set Gradle picks
    app/src/debug/                    cleartext network security config (debug builds only)
    app/src/test/                     Robolectric and JUnit tests (Keystore, SecureStore, Socket, SpkiPins, Telecom*, DeviceAndPush, Hardening)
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
succeeds only if the leaf matches one or a pinned CA certifies it link by link (a pinned certificate merely listed behind another leaf
proves nothing); roots and host name are not consulted (the staging gateway is self-signed; the connect signature binds the host, A1-PLAN
D9). Kotlin: `open(url: String, subprotocols: ReadableArray, spkiPinsBase64: ReadableArray, headers: ReadableMap, promise)`,
`send(socketId: Double, text: String, promise)`, `close(socketId: Double, code: Double, reason: String, promise)`.
`pvSocketTransport(socket, events, {spkiPinsBase64, headers})` is the calling package's `Transport`.

### PVTelecom: self-managed Telecom

```ts
registerPhoneAccount(): Promise<void>
reportIncomingCall(call: {callId: string, number: string, name: string}): Promise<void>   // incoming notification, full-screen intent
startOutgoingCall(call: {callId: string, number: string, name: string}): Promise<void>   // 'emergency' for a voip911 call, never 911 (section 12)
setActive(callId: string): Promise<void>      // rejects 'no_call' for a call Telecom or the user already ended
setHeld(callId: string): Promise<void>        // the same
endCall(callId: string, reason: 'local'|'remote'|'rejected'|'missed'|'answered_elsewhere'|'error'): Promise<void>
setMuted(muted: boolean): Promise<void>
setAudioRoute(route: 'earpiece'|'speaker'|'bluetooth'): Promise<void>                      // rejects 'route_unavailable'
getAudioRoutes(): Promise<{current: AudioRoute, available: AudioRoute[]}>
setRingback(on: boolean): Promise<void>      // the local ringback tone of an outgoing call (section 12)
requestPermissions(): Promise<{microphone, notifications, fullScreenIntent, phoneState: 'granted'|'denied'}>
getRingState(): Promise<{notifications, channel, fullScreenIntent, background, stayConnected, pauseIfUnused}>; openRingSettings(what): Promise<void>; clearMissedCalls(): Promise<void>  // A3-RINGING-AND-911.md
```
Events: `answer {callId}`, `reject {callId}`, `disconnect {callId}`, `hold {callId}`, `unhold {callId}`, `mute {muted}`,
`audioRoute {current, available}`. For a self-managed account Telecom draws no UI: it hands the app the incoming-call notification, and the
app's `MainActivity` (over the lock screen only while a call exists) is its full-screen intent. `requestPermissions()` asks for the microphone,
POST_NOTIFICATIONS and READ_PHONE_STATE; the full-screen-intent access (Android 14+) has no dialog, so it opens the settings page and reads
`'denied'` until the next call. Kotlin: `registerPhoneAccount(promise)`, `reportIncomingCall(call: ReadableMap, promise)`,
`startOutgoingCall(call: ReadableMap, promise)`, `setActive(callId: String, promise)`, `setHeld(callId: String, promise)`,
`endCall(callId: String, reason: String, promise)`, `setMuted(muted: Boolean, promise)`, `setAudioRoute(route: String, promise)`,
`getAudioRoutes(promise)`, `setRingback(on: Boolean, promise)`, `requestPermissions(promise)`, `getRingState(promise)`, `openRingSettings(what: String, promise)`, `clearMissedCalls(promise)`.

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
getAppVersion(): Promise<string>      // '0.1.0+<commit>'
requestUnlock(): Promise<boolean>   // true when the keyguard is not showing or the person unlocks it (section 12)
randomBytes(count: number): Promise<string>   // 16..64 bytes from SecureRandom, base64url; else rejects invalid_count (the PhotonID sign-in's PKCE)
openBrowser(url: string): Promise<void>       // ACTION_VIEW, BROWSABLE; only an https page on the PhotonID issuer's host (A3-SIGNIN.md); invalid_url, no_browser, browser_blocked
```
Kotlin: `getCellularState(promise)`, `isEmergencyNumber(number: String, promise)`, `openDialer(number: String, promise)`, `getModel(promise)`,
`getOsVersion(promise)`, `getAppVersion(promise)`, `requestUnlock(promise)`, `randomBytes(count: Int, promise)`, `openBrowser(url: String, promise)`. **Constants** (the one exception to "every call is a Promise"): `NativeModules.PVDevice.buildConfig`
is `{apiOrigin, gatewayUrl, gatewaySpkiPins: string[], firebaseConfigured, debug, versionName, versionCode, commit, oidcIssuer, oidcClientId, oidcProject, oidcRedirectHost}` from BuildConfig, and works in
the M0 stub. `adapters.ts` `routeDeviceState(cell, osSaysEmergency?)` makes the calling package's `DeviceState` (`power_off` reads `radio_off`;
an unknown SIM reads `absent`, which never blocks a handoff).

### PVPush: FCM

```ts
getToken(): Promise<string | null>   // null when Firebase is not configured in this build (and never an error for that)
deleteToken(): Promise<void>         // signing out: the push address stops working; resolves whatever happened
```
Events: `token {token}`, `message {data: Record<string, string>}` (none while the phone is not paired). Kotlin: `getToken(promise)`, `deleteToken(promise)`; `push/PushEvents.sink` is where
`PhotonMessagingService` hands tokens and messages (the `firebase` source set; the `nofirebase` one is an empty service).

### The push message (the gateway's contract with PVPush; lane G, as built; [A3-PUSH.md](A3-PUSH.md))

An FCM **data** message, `android.priority` HIGH, `ttl` 30 s, `collapse_key` = the call id. Every value is a string; nothing else is in it.

| `t` | other keys | The app does |
|---|---|---|
| `call` | `c` the call id (a lower-case UUID: exactly the `call_id` of the `ring` that follows), `n` the caller's number (`from.number`), `name` the caller's name (left out when none) | `PVTelecom.reportIncomingCall({callId: c, number: n, name})` at once, then connect (`PVSocket`) and claim it |
| `cancel` | `c`, `r` (`gone` the caller hung up, `answered` another phone took it; an older gateway leaves it out) | `PVTelecom.endCall(c, 'remote')`; no socket needed; `r` decides what the missed call leaves behind |

**Claiming:** the gateway holds the INVITE (180 to the caller at once) up to FreeSWITCH's own CANCEL (the extension's ring time). When the device
connects (`connect`, then `ready`; `ready.calls` does **not** list the held call), the gateway sends `ring {call_id: c, from, sdp, ice}` straight
after `ready`: answer or decline it as any ring. A connect that gets no `ring` for `c` within about 3 s means the call is gone: end it
(`'missed'`). **Token:** send `PVPush.getToken()` as `push: {kind: 'fcm', token}` with enrollment or pairing (Android only), and each `token`
event to `POST /devices/v1/self/push` with `pushProof(signer, deviceId, {kind: 'fcm', token}, nowSeconds)` from `@photonvox/calling`.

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
- Signing: the committed standard `debug.keystore` signs debug builds, so a new APK upgrades the last one in place. A release is signed with Photon's own
  key, kept outside the repo, or not made at all; the version code and commit come from git: [ANDROID-RELEASE.md](ANDROID-RELEASE.md) (also pins and the certificate's renewal).
- Permissions (the Firebase variant was built once with a made-up `google-services.json` to prove it compiles; the real file has not been
  seen): INTERNET, ACCESS_NETWORK_STATE, WAKE_LOCK, VIBRATE, RECORD_AUDIO, MODIFY_AUDIO_SETTINGS, BLUETOOTH_CONNECT, MANAGE_OWN_CALLS,
  POST_NOTIFICATIONS, USE_FULL_SCREEN_INTENT, READ_PHONE_STATE, FOREGROUND_SERVICE (+ `_MICROPHONE`, `_PHONE_CALL`), RECEIVE_BOOT_COMPLETED. **No CALL_PHONE.**
  `telephony`, `microphone` and `camera` features are `required="false"` (tablets install it). React Native adds
  ACCESS_LOCAL_NETWORK (Android 17's local-network access, for a LAN dev server) to **debug builds only**; the release APK lacks it. SYSTEM_ALERT_WINDOW is removed everywhere.

## 5. Tests without an emulator

There is no emulator and no `/dev/kvm` here: nothing runs on a device until Connor's phone. So:

| Layer | What | Where |
|---|---|---|
| Types | `tsc --noEmit`, strict, over the app and the calling core | `npm run typecheck` |
| Jest | the fakes (`fakes.ts`: every module, with WebCrypto signing), `adapters.ts` (key maker, key store, transport, `routeDeviceState`), config, `App` over the fakes and over `stubNative()` (every module says `not_implemented`, the app still renders), **contract-drift**: contract.ts against the Kotlin sources (module names, `@ReactMethod` names and `Promise` argument, events, registration) and against this file, and **the look** (section 11: tokens in step, no typed color, contrast, every icon beside a word, the brand row) | `npm test` |
| JVM | Gradle `testDebugUnitTest`: JUnit for the pure logic, Robolectric for the glue, a TLS WebSocket server for PVSocket (section 9), the emergency-label and ringback rules | `android/app/src/test/` |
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
first run grant microphone and notifications, "use full-screen notifications", and exempt PhotonVox from battery optimization. If a pairing or the connection fails on an Android 17 phone, check Settings > Apps > PhotonVox > Permissions > Nearby devices (local network): allow. The demo
values can also be typed on the phone in Developer settings. The first build downloads Gradle, the NDK (27.1), React Native's and
react-native-webrtc's artifacts (a few GB); later builds are quick and work offline. Pin for the self-signed staging gateway:
`openssl s_client -connect <host>:443 </dev/null | openssl x509 -pubkey -noout | openssl pkey -pubin -outform der | openssl dgst -sha256 -binary | base64`.

**The demo APK** (staging gateway and the dev vox-api on the LAN): `apps/mobile/scripts/build-demo-apk.sh [--api-origin URL] [--gateway-url URL] [--pins PIN[,PIN]]`.
The defaults are `http://10.10.0.80:8113`, `wss://10.10.0.60:8443/v1/device` and the pin in `~/.config/photonvox/gateway-10.10.0.60.pin` (public). It runs
`assembleDebug` with `-Pphotonvox.apiOrigin`, `-Pphotonvox.gatewayUrl` and `-Pphotonvox.gatewayPins` (the same as `gatewaySpkiPins`), uses the toolchain of section 5, targets SDK 36 (`--target-sdk 37` overrides; an app that targets 37 must hold ACCESS_LOCAL_NETWORK on Android 17 to reach a LAN host, and nothing here requests it), and prints the APK's path, size and sha256 and nothing else (no pin, no key). The pairing screen says `Will pair with <host>` (the API's), so what the phone will talk to is visible before pairing (it only echoes the configuration). A debug build allows the plain `http` API origin; a release build never does.
`--look` builds the look build instead (`-PpvLook`, `assembleLook`, `dist/photonvox-look.apk`): id `com.photonind.vox.look`, name "Vox look", debug key, so it installs beside an installed PhotonVox and replaces nothing; `src/look` takes away the pairing link and the sign-in redirect (they stay with the installed app). The build type exists only with `-PpvLook`. It has its own data: pair it with a code, and sign out in it before removing it.

**PhotonID sign-in** (A3-SIGNIN.md): `build-demo-apk.sh` also takes `--oidc-issuer URL --oidc-client-id ID --oidc-project ID` (all three or none; public values, passed as
`-Pphotonvox.oidcIssuer`, `oidcClientId`, `oidcProject`). With none, the Pair screen is the code-only screen; with all three it shows **Sign in** above the code card. The manifest has a second
`MainActivity` filter, scheme `com.photonind.vox` with no host, for the redirect `com.photonind.vox:/auth/callback`; `src/AppShell.tsx` sends that link to `hub.signInFinish`, never to the Pair field.
The code lives in `src/auth/` (PKCE, discovery, the code exchange, the line search and the enrollment), and the access token stays in the hub's memory until the phone is enrolled.

## 7. Rules for every lane

This file stays at most 485 lines (a Jest test checks). Work on your own branch; do not edit `docs/BUILD-LOG.md`; keep `make test-mobile` and `make test-calling` green; no runtime dependency in
`packages/calling`; never log or display a key, signature, token or code; 911 is never delayed, refused or sent over ACTION_CALL (`route()`
decides, `openDialer` hands off); every new native method goes into contract.ts, the Kotlin stub, `fakes.ts` and this file together.

## 8. GATE A3a: what Connor provides

Nothing blocks the demo on Firebase or the stores. For **the demo** Connor needs to give:

1. **The staging values:** vox-api origin, the gateway's WSS URL and its certificate's SPKI pin (command in section 6), and a **pairing
   code** from the staging web app for a phone user linked to a person, on an instance that has a gateway (CT 610 is).
2. **A phone:** Android 8.0 or newer (14 or newer is the case we design for), "install unknown apps" allowed, a SIM or not, on a network that
   reaches the gateway.
3. **A decision:** `targetSdk` 37 (as built) or 36 for the demo APK: the demo script builds 36 (section 6); 37 needs a runtime local-network request first.

To **switch on ringing a killed app** (BUILD-GUIDE A3 and ARCHITECTURE decision 22), and later to ship:

4. **A Firebase project** with an Android app `com.photonind.vox` (add the debug keystore's SHA-1); its `google-services.json` goes into
   `apps/mobile/android/app/` (never committed).
5. **The FCM service account** (HTTP v1 key) for the gateway hosts: a secret in `~/keys`, Bitwarden and one other place, never in the repo;
   `gateway/install.sh … --fcm-service-account <file>` puts it on an engine (root 0600; A3-PUSH.md section 4).
6. **Google Play Console** as an organization (Photon's legal entity and D-U-N-S, question 13) and the **upload key**, held like
   PhotonBoard's (`~/keys`, mode 600, never printed), for the internal-test track (the `release` build's signing: [ANDROID-RELEASE.md](ANDROID-RELEASE.md) section 2).
7. Later, with A4: the test emergency number (GATE A4b), and the release-build check that no test number is in a release bundle.

## 9. As built: native modules (lane N, 2026-12-20)

Every stub is replaced; names, `@ReactMethod` lists and events are unchanged (contract.ts untouched); `EventHub` is the only way an event reaches JS.

- **PVKeystore.** EC P-256 in AndroidKeyStore (`pvdev:<alias>`), StrongBox first, then the phone's TEE; `PURPOSE_SIGN`, SHA-256, no user
  authentication. `SignatureCodec` makes the Keystore's DER into 64-byte P1363 (short r or s left-padded, a leading `0x00` dropped; any
  malformed DER is refused) and `Spki` checks the 91-byte form. Tested on fixed DER and on `contract/calling/v1/vectors.json`
  (the vectors' signatures verify through the codec). Rejects `no_key`, `bad_data`, `sign_failed`, `keystore_error`.
- **PVSecureStore.** A non-extractable AES-256 key in the Keystore wraps each value (AES-GCM, the entry name as associated data) in app-private
  SharedPreferences; the stored name is a SHA-256 of the key name. A value that no longer decrypts reads as `null`; a Keystore *error*
  rejects `store_error` and keeps the entry (a bad tag or a permanently lost key drops it). EncryptedSharedPreferences is not used.
- **PVSocket.** OkHttp 4.12. Pins (`sha256/` prefix tolerated): `PinnedTrustManager` accepts a pinned leaf, else a chain signed link by link
  (each by a CA, in its dates) up to a pinned certificate; no host-name check; an expired pinned certificate is refused (renew the staging one
  first). `ws://` only in debug builds (the app itself dials `wss://` only: the calling core signs the connect string for wss, so `link.ts` and the pair answer refuse ws in every build). Subprotocols build `Sec-WebSocket-Protocol`; JS cannot set Host, Upgrade, Sec-WebSocket-* headers. Ping
  20 s. `close` is emitted once and last; the app's own close code is reported. Rejects `bad_url`, `insecure_url`, `bad_pin`, `bad_header`,
  `not_open`. Tested against MockWebServer over TLS (pins, forged chains behind a public pinned certificate, system trust, both closes).
- **PVTelecom.** Self-managed account (`tel:` and `sip:`); `TelecomController` owns calls by id (a push-reported call and the same call from JS
  are one; a command that beats Telecom's Connection waits for it). Incoming: notification on a HIGH channel with a full-screen intent
  (MainActivity, over the lock screen only while a call exists), CallStyle on Android 12+, repeating ringtone, 90 s timeout; Answer opens
  MainActivity with a per-call token (it is exported: a forged intent answers nothing), Decline is a receiver; a new process cancels the
  notifications it does not know. An answered call JS does not take (`setActive`/`endCall`) in 30 s ends as `error`. **Mute:**
  `setMuted` only records it; the media lane mutes the track. **Audio:** the legacy `CallAudioState` API; a route set before a call is applied
  at `setActive`. **Emergency numbers** never reach Telecom as `tel:` (section 12); a real 911 or 933 is refused.
- **PVForeground.** `PhotonForegroundService` (`microphone|phoneCall`) runs while a call exists or "stay connected" is on. It tries both types and
  falls back to `phoneCall` alone (Android 14 refuses `microphone` from the background or without RECORD_AUDIO); `setActive` starts it again so
  it can take the microphone once the app is in front. If the system refuses every type it stops and releases "stay connected" (`start` has
  resolved by then). Rejects `not_allowed`, `not_permitted`. PVTelecom `setActive` and `setHeld` reject `no_call` for an ended call.
- **PVDevice.** Service state needs READ_PHONE_STATE; when the OS will not say, the answer leans toward the dialer (in service, or
  emergency only with no SIM, or power off in airplane mode), because the phone's dialer can place 911 where PhotonVox cannot. `openDialer`
  takes digits and `+*#` only, ACTION_DIAL with `Uri.fromParts("tel", ...)`; a test fails if any source uses ACTION_CALL or CALL_PHONE.
- **PVPush.** `PushBackend` is Firebase code in the `firebase` source set and empty in `nofirebase`. `PhotonMessagingService` hands data
  messages to `PushHandler`: always to JS (held until JS subscribes). The gateway sends `{t:"call", c:<id>, n:<number>, name?}` and `{t:"cancel", c}`
  (long key names still parse); a cancel ends a call still ringing. With JS not running a call is reported to Telecom, then `PhotonHeadlessService`
  runs the JS headless task **`PhotonVoxIncomingCall`** with `{callId, number, name}` (`index.js` registers it, section 12); a pushed call JS never
  claims ends as missed after 60 s. Compiles and passes with a made-up `google-services.json`.
- **Manifest (aapt of the release APK).** Exported: MainActivity and `PhotonConnectionService` only (the foreground service is 0x84; `ProfileInstallReceiver`
  is removed). Not provable here: a call on a phone, StrongBox, the real gateway's pin, FCM, Android 14+ limits (GATE A3).

## 10. The pairing link (lane Q: the admin panel)

Users, Manage, **Pair a phone** shows the admin who just made the code (and no one else, and not after it expires) a QR code, the code to type
("Enter this code in the app"), the 15-minute countdown, a **Copy link** button and, under Links, both links. `POST /tenants/{tid}/phone-system/users/{user}/pairing-codes`
answers `{id, code, payload, app_link, expires_at, expires_in}`: `payload` is the web link (unchanged), `expires_in` the seconds left by the server's clock (the countdown runs from it, so an admin's wrong clock cannot show a fresh code as expired), `app_link` is what the QR code holds:

```
photonvox://pair?c=<code>&a=<API origin>&g=<gateway device URL>[&p=<pins>]
```
- **Keys, exactly:** `c` the bare code (8 characters, no hyphen; the app also takes it typed with one, in any case), `a` the origin a phone reaches vox-api at
  (`API_URL`, else the origin the admin's request came to), `g` the line's gateway device URL (`wss://host[:port]/v1/device`, from the instance's `set-gateway`),
  `p` only when `GATEWAY_PINS` lists that gateway: one or more standard-base64 SPKI SHA-256 pins, comma separated (key rotation; the app keeps up to 4, all
  of them pin the socket; the form `PVSecureStore` `gateway_pins` and `gatewaySpkiPins` hold). No other key; an unknown one is ignored.
- **Parsing:** every value is percent-encoded (`%2B` for the `+` of a base64 pin: a parser that turns `+` into a space is wrong); decode each value once.
  A link without `c` (the only required key), or whose `a` is not `http(s)://host[:port]`, whose `g` is not `wss://` (`ws://` never) or whose `p` holds a bad pin,
  is refused with no network call. The pairing then is `POST <a>/devices/v1/pair` (A1-PLAN 7.3). The socket to `g` is pinned with the pins from `p` plus the build's
  baked ones (`gatewaySpkiPins`) and the developer settings'; only with none at all are system roots and the host name used. A plain `http` `a` works in debug builds only (section 4).
- **A link that arrives by intent** (a tapped or pasted link, as opposed to a scan made in the app's own scanner) is untrusted: any web page or app can fire one naming a
  server of its own. The app never pairs on open: the link fills the field, and only a tap on Pair makes it POST to `/devices/v1/pair`. A debug build (demo, look, dev), which honors the link's servers,
  first shows the API host (`a`) and the gateway host (`g`); a release build shows no server, as it sends the code only to its own and refuses a link naming another, in its own words.
  The intent filter is narrow: scheme `photonvox`, host `pair`, no wildcard host. (A scan in the app's own scanner is the user's own act, and the same screen and rules apply.) The manifest has the filter (section 12); the app has no scanner, so no CAMERA permission: the link opens from the phone's camera app or a pasted link.
- **Settings (vox-api):** `API_URL` (empty: the request's origin; set it when the admin's address is not the phone's, as on a LAN demo) and
  `GATEWAY_PINS` (`wss://host[:port]=<pin>[,<pin>]`, entries separated by spaces or `;`; the openssl command in section 6 makes a pin). Both are checked at startup in production (a bad port or an unterminated IPv6 host in `API_URL` is refused there). `manage pairing-code` (staff, piped) answers
  with the same `app_link` when `API_URL` is set (it has no request to take the origin from; without it the key is absent).
- **Care:** the link holds a live code. The web app draws it in the browser (`qrcode-generator` 2.0.4, no request), keeps it in the panel's state only, never in storage,
  the audit trail or a log, and removes it at expiry. The app must not log it or keep it after the pairing. **Copy link** puts the live link on the system clipboard, where it stays after expiry and
  may enter a clipboard history: a code lives 15 minutes and works once, so the web app does not clear it (it cannot tell whether the clipboard still holds the link); at expiry it drops the code
  from its state. Paste the link, then let it lapse.

## 11. The app (lane J, as built)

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
frame, no id, no peer); if the dialer can't be opened, PhotonVox places the call itself (with the notice before first use, the true banners and the reports: [A3-RINGING-AND-911.md](A3-RINGING-AND-911.md)). `voip911` (no radio or no service) goes to the engine at once. Nothing waits on a permission: the hub's own microphone check
is skipped, and `requestMicrophone` (what the media adapter calls before `getUserMedia`) never opens the Telecom permission flow while an
emergency call is up. A microphone that is not already allowed answers `false`, the engine places the call receive-only and tells the person
(`no_microphone`). Tested with the real `rnMedia` wired to the hub (`__tests__/hub.test.ts`), not only with `FakeMedia`. **Telecom is told an
emergency call as `number: 'emergency'`, name `Emergency call over PhotonVox`, never `911`**: `TelecomManager.placeCall` on a `tel:` address that
is an emergency number goes to the phone's own emergency path, not the self-managed account (Kotlin gives Telecom `sip:emergency@photonvox.invalid` and refuses a real emergency number; section 12). A
blind transfer's target goes through `route()` like a dial (`hub.transfer` is async): an emergency number is never sent to the gateway as a
transfer target. A call back never opens the dialer (`dial(n, {handoff: false})` refuses first). Sign out is refused while an emergency call is
up (`signOut()` answers `false`; Settings says why). Recents never offers a call back for an emergency call. The test emergency number is a
`RouteConfig.testNumber` only when `debug` is true (`routeConfig()`); nothing sets one yet.

**Pairing.** The Pair screen takes a code (`ABCD-2345`), the web link (`https://<web origin>/pair#CODE`, any https origin: vox-api checks the code,
and the link's own host is never used) or the app link. The app link reaches the app as a VIEW intent through the manifest's
`photonvox://pair` filter (section 12), or is pasted. A QR code carries the same link:

    photonvox://pair?c=CODE&a=API_ORIGIN&g=GATEWAY_URL&p=PIN[,PIN]        values percent-encoded; only c is required

**A link is outside input and decides nothing by itself.** It is put in the field, a debug build says which server the code would go to ("Will pair with <host>, calls through <host>"
above the field, "This pairs the phone with ..." under the button; a release build shows neither, its code going only to its own server, but keeps "No server is set. ..."), and nothing is sent until the person taps Pair (a paired phone shows the link's server in Settings before "Use the link"
signs out). In a **release build** `a` (and with it `p`) is honored only when it is the origin the build or the developer settings already name,
else the link is refused ("names a different server"; `pairDevice` re-checks it, and an unusable link never offers to sign out); a **debug build**
honors `a`, `g` and `p` freely, for a demo or dev stack. A demo build therefore needs `-Pphotonvox.apiOrigin` (or Developer settings) for a typed
code, and the gateway pin comes from the build or from a link.

`a` is vox-api's origin (https; http only in debug builds; in a release build it must equal the configured one), `g` the gateway's wss URL (honored in **debug builds only**; a release build dials
the gateway vox-api names, D9), `p` the gateway certificate's base64 SHA-256 SPKI pin(s). The app makes a Keystore key (`pv-device-...`), signs the
pair string, `POST {origin}/devices/v1/pair` `{code, public_key, key_alg: 'ES256', platform: 'android', model, app_version, label, proof: {t, sig}}`
and keeps the answer `{device_id, tenant_id, gateway_url, line}`: `device_id`, `tenant_id`, `user_key`, `api_origin`, `gateway_url`, `pin` in
PVSecureStore (SECURE_KEYS), the device record `device:<tenant>:<user>` (alias), and `line` and `stay_connected`. Any failure deletes the key again.
Sign out, a gateway `signed_out` (4410) and a lost key wipe: every call ended, Telecom told, session stopped, `deleteKey`, the record, `PVSecureStore.clear()`,
`PVForeground.stop()`. 4401 is never a wipe ("not recognized", Try again); 4409 offers "Use it here".

**System bars.** The app draws edge to edge (`edgeToEdgeEnabled`, and Android 15+ enforces it). React Native's `SafeAreaView` is a plain View on Android, so `react-native-safe-area-context` (below) measures the insets and `AppShell` applies them: the
frame pads the status bar and cutout at the top and the sides; the tab bar adds the navigation bar's height to its own padding; the screens without a tab bar (call, Pair) pad the bottom instead. The screens carry no status-bar padding of their own;
on the tabs the status bar's area takes the brand row's surface. Both bars stay transparent with light icons whatever the system's theme (a dark AppCompat theme, night mode forced in `MainApplication`, `enforceNavigationBarContrast` off: no veil
behind a three-button bar; only on Android 8 and 9 React Native paints the navigation bar a translucent dark itself), and the launch window is `--bg` with the launcher's picture (`launch_screen.xml`; Android 12+: `values-v31`). Jest checks the padding with injected metrics; how all of it looks on a 3-button or gesture phone is for the
phone.

**Screens** (dark only, 56 dp targets; "The look" below): Pair (the large Photon heading; + an emergency button that only opens the dialer); four tabs in a bottom bar (an icon over its word, the current one a soft accent pill), each under the same
brand row: Dialer (keypad, number field, parked-call picker), Recents (the last 100 calls, call back), People (presence by extension: names need a PhotonID token the device does not have) and Settings (account, Stay connected, microphone, server
fields, version, diagnostics, sign out); the call screen (answer/decline, mute, Phone/Speaker/Bluetooth, hold, DTMF pad, blind and attended transfer, park, add call, hang up, timer, line label, the engine's notices, urgent ones for emergency calls)
and the 911 notice, both without a brand row. Under 712 dp of height inside the bars (`ROOMY_HEIGHT`, `AppShell`) the tabs go compact (smaller gaps, a 56 dp field and keys; never a smaller target or type), so Call needs no scrolling on a 360x640
phone; the call screen too (smaller gaps, its stacked controls and keys at 56 dp), so Hang up sits no lower there than before the icons. Paste is the text field's long-press (no clipboard module). **Stay connected** (after an update or restart: [A3-RINGING-AND-911.md](A3-RINGING-AND-911.md) section 4): `PVForeground.start/stop`; the client stays up in the background (otherwise
it rests when the app is hidden and no call is up) and a network change drops the socket so it reconnects at once (NetInfo).

**The look** (2026-12-28): the Photon design guide (photon-ui `DESIGN.md`), dark only: `SCHEME` in `src/ui/theme.ts` is the one switch (the light values stay in the generated tokens; the Android side is `res/values/styles.xml` and `MainApplication`).
*Tokens:* `node scripts/make-tokens.mjs` writes `src/ui/tokens.ts` from `web/src/tokens.css` (`--accent-soft`, a `color-mix`, becomes the accent at 16% alpha); `tokens.test.ts` fails when the two differ, when a color is typed anywhere else (`src/`,
Kotlin, `res/`) and when a text or edge pair of the kit (`src/ui/kit.tsx`) is under 4.5:1 or 3:1. Filled buttons are `--accent-strong` or `--danger-strong` under white; Call and Answer are white (`--on-ok`) on `--ok-strong`, large text only (19 bold, never under 19 dp drawn at any font size setting, and so is the Decline beside Answer; `--sev-ok` stays a status color).
A status is a word or a shape with its color, never the color alone.
*Icons:* Material Design Icons, only the paths in use (`src/ui/icons.ts`; license: `apps/mobile/NOTICE`), each beside its word and hidden from the screen reader (`icons.test.tsx`). `scripts/make-icons.mjs` (its header says how to run it) draws every
picture: the PNGs `<Icon>` tints (React Native has no SVG; no native code added), the notification icons (`ic_stat_pv_*`, their color `--brand`), the launch picture, the launcher icon and the reviewer's sheet `preview/icons-preview.png`. The launcher
icon is the suite's icon family (photon-ui `DESIGN.md`, "App icons"), drawn from the copy `scripts/photon-app-icons.mjs` (never edited here). To pick up a change there: in a photon-ui checkout
`node scripts/app-icons.mjs --copy-to <this-repo>/apps/mobile/scripts`, then `node scripts/make-icons.mjs` here, and commit what changed; a test fails while the pictures and what they were drawn from are out of step.
*Open-source notices* (Settings, at the bottom): `src/notices/notices.json`, written by `scripts/make-notices.mjs` from what ships (the release JS bundle's npm packages, `notices/android.json`: both releases' Maven modules, with and without push, the icons, and `notices/upstream`: the other projects' code inside the native libraries and copied files, with their fetched texts; `notices/upstream/FETCHING.md` says how to do it again). After a dependency change run it with `--android`
(asks Gradle, reads the debug APK); `--check` fails when an input changed since. `notices.test.tsx` runs `--check`; `build-release-apk.sh` refuses unless `--check --android --release` passes on the APK it built (with or without push), and `--release` also refuses an `open` item nobody marked `allowed` in the manifest; `scripts/check-notices-refused.sh` proves the refusals.
*Preview:* `apps/mobile/preview` (own `package.json`; `npm ci`, then `node shots.mjs --out=<dir>`; options in the script's header) draws every screen over the fakes in Chromium and writes an `INDEX.txt` with the dialer's measurements. It is a look,
not a proof of how Android draws: the launcher icon, the launch screen, the bars and the notifications need a phone.
*A brand inside the app (prepared, not in use):* `src/ui/brand.ts` alone says which mark and name the tabs' brand row shows (`useBrand()`: the Photon ring and "PhotonVox"); `Brand` draws a mark of any ratio, and tests fail if a screen draws the ring,
the name or the brand yellow itself. It is for a resale partner's brand one day (the partner who sold the service), never a customer's own. Nothing can set one: no setting, no server field, no partner's accent color, and where a brand would come from
is not decided. The launcher icon, the app's name, the launch screen, the notifications, Pair's heading and every sentence that names the app stay Photon.

**Dependencies added** (versions at least two weeks old): `@testing-library/react-native` 13.3.3 (dev; 14 needs a new renderer package) and
`@react-native-community/netinfo` 12.0.1 (a native module, autolinked; its absence only slows network-change detection) and
`react-native-safe-area-context` 5.9.1 (a native view, autolinked; the system-bar insets above; Jest uses the library's own mock, `jest.setup.js`).

**Still open after the integration:** (1) **Permissions:** `requestPermissions()` can open the full-screen-intent settings page; the hub asks only when the
microphone is not allowed (and never during an emergency call), so grant everything once on first run before a demo. (2) **DTMF:** react-native-webrtc 155
has no `RTCDTMFSender`, so digits go as the gateway's `dtmf` message and need the gateway to announce the feature; confirm on staging. (3) **Early media**
and **paste**: confirm early media on staging; there is no paste button (no clipboard module), the text fields' long-press pastes.

## 12. The integration (branch `a3/int`: N, Q, G and J merged, 2026-12-20)

- **Pairing link.** The manifest has one narrow intent filter on `MainActivity`: VIEW, DEFAULT, BROWSABLE, scheme `photonvox`, host `pair`, no wildcard host; a Jest
  test reads it. No CAMERA permission. The app never pairs on open (section 11). Keys `c`, `a`, `g`, `p`: Q writes them (section 10), `pairing/link.ts` reads them.
- **A pushed call, app killed.** `index.js` registers the headless task `PhotonVoxIncomingCall` (`src/calling/incomingCall.ts`; a test compares the name with the
  Kotlin `PushHandler.HEADLESS_TASK`). It makes the runtime's one hub (`src/calling/shared.ts`, which `App.tsx` uses too), connects, and `claimPushed(callId)`
  waits for the gateway's `ring`: an answer or decline the user gave in the system UI before the ring arrived is applied to it; with no ring `CLAIM_GRACE_MS` (3 s) after
  `ready`, or `CLAIM_MAX_MS` (40 s), the call is gone: Telecom is told `missed` and a late ring is dropped. The native 30 s answered-claim timeout is only a safety net.
- **Push cancel.** `{t:'cancel', c}` reaches the hub as `engine.remoteCancel(c)` (new in `@photonvox/calling`: ends a call still ringing or being answered, sends nothing,
  history `caller_gone` = missed); a cancel before the ring is remembered and the ring dropped. A call push (`{t:'call', c, n, name}`) starts `claimPushed`.
- **Push token.** The pairing carries `push: {kind:'fcm', token}` when `PVPush.getToken()` has one. A `PVPush.token` event, or an app start with a token whose SHA-256 is not the
  one kept (`push_sent`; the token itself is never stored), goes to `POST /devices/v1/self/push` with `pushProof`, one at a time, each proof time later than the last.
  A refusal is not remembered, so the next start tries again.
- **`call_gone`.** An answer or decline the gateway refuses with `call_gone` ends the call in the engine, so the ring screen goes away and Telecom hears `missed`.
- **`no_call`.** `setActive` and `setHeld` reject it for a call Telecom or the user already ended; the hub then ends its own call (decline while ringing, else hang up).
- **Lock screen.** Over the keyguard `MainActivity` shows only while a call exists (section 9). The simple rule: only the call screen is reachable there. "Add call" first asks
  `PVDevice.requestUnlock()` (`KeyguardManager.requestDismissKeyguard`; false on cancel or error, and then the call screen stays), and when the app goes to the background
  (the screen locked) the app returns to the call screen. People, Recents and Settings are never shown over the keyguard.
- **Emergency over PhotonVox (voip911).** `route()` hands a number on a phone with cellular service to the dialer (`openDialer`, ACTION_DIAL), and that path never reaches
  Telecom. Only a phone with no service places it itself: the hub tells Telecom `number: 'emergency'`; Kotlin gives Telecom `sip:emergency@photonvox.invalid` for the self-managed
  account (never `tel:`), and `startOutgoingCall` rejects `emergency_number` for 911, 933 or what the OS says (`isEmergencyNumber`), placing nothing; an extension such as 110, 118 or 119 that the OS does not call an emergency number is an ordinary call (as `sip:`).
  **112 (or 110, 118, 119) as a colleague's extension (2026-12-22, A1-PLAN §11.6):** the hub passes the extensions of the gateway's presence list
  (the one the People screen shows: extensions seen registered or on a call, first digit 1-8, 2 to 5 digits, offline afterwards within the session,
  replaced by each full snapshot; watched for the whole shell by `AppShell` `usePresenceWatch`, so empty only until the first snapshot) to `route()`
  (`RouteConfig.extensions`). An extension that is offline and never seen in this session is not in it, so it still follows the OS rule (the dialer,
  or voip911): the safe direction. 999, 000 and 08 can never be in it. A number the OS calls an emergency number that is exactly such an extension is an
  ordinary `voip` call (`reason: extension`), and the hub tells Telecom `number: 'extension'` (`CallAddress.EXTENSION_LABEL`, `sip:extension@photonvox.invalid`,
  no digit) with the name of the colleague when known, else `Extension 112` (digits are fine in the name, not in the address). Kotlin never gets the digits
  and its own `isEmergencyNumber` read is not a second opinion: the digits are still refused where the OS says they are an emergency number, and the label
  is the only pass. 911 and 933 are never relabelled. A complete directory (vox-api `/tenants/{id}/me/directory`) would be a better source: a follow-up.
  Not proven without a device: that Telecom places a self-managed call on that address without treating it as an emergency dial (GATE A3).
- **Ringback.** The engine's tone `ringback` (outgoing call ringing, no early media) is played through `PVTelecom.setRingback(on)` (`ToneGenerator`, `TONE_SUP_RINGTONE`, voice-call stream,
  so it follows the route) and stopped on answer, early media, end, sign-out and by Kotlin at `setActive` and when no call is left. An emergency handoff plays nothing.
- **Validation errors.** vox-api's 422 on `/devices/v1/*` never names an `input`, and nor does any 422 about a secret field (token, code, sig, password...) or a whole object.
- **Chain.** Migration `0023_device_push` follows `0022`; one head (a test). The contract additions pass in Python, Go and TypeScript.
- **Not provable here:** a call on a phone, Telecom, the keyguard dialog, the tone's audibility, FCM, Android 14+ limits: GATE A3.
