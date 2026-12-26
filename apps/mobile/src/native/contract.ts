// The JS <-> Kotlin contract of the PhotonVox Android app (docs/A3-ANDROID.md, "The native modules"). One interface per module, named
// like the Kotlin class without "Module" (PVKeystore -> PVKeystoreModule.kt). Every method returns a Promise. A Kotlin stub rejects with
// code 'not_implemented' until its lane replaces it; src/native/fakes.ts is the pure-JS twin the tests use.
//
// Binary data crosses the bridge as base64url text (RFC 4648 section 5, no padding), the same encoding `@photonvox/calling` uses.
// Events go the other way through RCTDeviceEventEmitter as "<Module>.<event>" (events.ts types them).
//
// __tests__/contract-drift.test.ts reads this file's CONTRACT table and the Kotlin sources and fails when a method, a module name or an
// event name exists on one side only.

/** base64url, no padding. */
export type Base64Url = string

/** The error code a Kotlin stub rejects with (modules/NotImplemented.kt). */
export const NOT_IMPLEMENTED = 'not_implemented'

// ---------------------------------------------------------------------------------------------------------------------------------
// PVKeystore: device keys in the Android Keystore. P-256, non-extractable, StrongBox when the phone has it, else the TEE; never exported.

export interface PVKeystore {
  /** Makes the key for `alias` if there is none (idempotent), and returns its public half. */
  ensureKey(alias: string): Promise<{ publicKeySpki: Base64Url }>
  /**
   * ECDSA P-256 over SHA-256 of the bytes `dataBase64Url` decodes to. Resolves to the IEEE P1363 signature (r||s, 64 bytes, base64url):
   * the Keystore signs DER, so Kotlin converts. Rejects 'no_key' when there is no key for `alias`.
   */
  sign(alias: string, dataBase64Url: Base64Url): Promise<Base64Url>
  hasKey(alias: string): Promise<boolean>
  /** The wipe. Resolves also when there was no such key. */
  deleteKey(alias: string): Promise<void>
}

// ---------------------------------------------------------------------------------------------------------------------------------
// PVSecureStore: small strings, encrypted at rest (a Keystore-wrapped AES key; EncryptedSharedPreferences-style). Not for secrets that
// must survive a wipe, and never for the device private key (PVKeystore holds that).

export interface PVSecureStore {
  /** null when the key was never set. */
  get(key: string): Promise<string | null>
  set(key: string, value: string): Promise<void>
  /** Resolves also when the key was not set. */
  remove(key: string): Promise<void>
  /** Every key, for the sign-out wipe. */
  clear(): Promise<void>
}

/** The keys the app keeps in PVSecureStore. */
export const SECURE_KEYS = {
  deviceId: 'device_id',
  tenantId: 'tenant_id',
  userKey: 'user_key',
  apiOrigin: 'api_origin',
  gatewayUrl: 'gateway_url',
  pin: 'pin',
  /** Developer settings: comma-separated base64 SPKI pins that override the build's. */
  gatewayPins: 'gateway_pins',
} as const

// ---------------------------------------------------------------------------------------------------------------------------------
// PVSocket: the signaling client's WebSocket (an OkHttp WebSocket on the Kotlin side), with certificate pinning.

export type SocketId = number

export interface PVSocketOpenOptions {
  /** wss:// (ws:// only in a debug build, which allows cleartext). */
  url: string
  /** Offered subprotocols, in order ('photonvox.calling.v1'). */
  subprotocols: string[]
  /**
   * Standard base64 (with padding) SHA-256 of a certificate's SubjectPublicKeyInfo, the same form as OkHttp's "sha256/<this>" pins.
   * Empty: normal TLS verification (system roots and the host name). Not empty (SpkiPins): the handshake succeeds ONLY when the server's
   * leaf certificate (the key that signed the handshake) matches a pin, or the leaf is certified up to a pinned CA: each certificate of
   * the chain, from the leaf to the pinned one, is signed by the next, each signer is a CA (CA:true) and every one is within its dates.
   * A pinned certificate that is merely listed behind some other leaf proves nothing (it is public). System roots and the host name are
   * then NOT consulted (the staging gateway is self-signed; the connect signature binds the host, A1-PLAN D9).
   */
  spkiPinsBase64: string[]
  headers: Record<string, string>
}

export interface PVSocket {
  /**
   * Starts the connection and resolves AT ONCE with its id, before the handshake finishes; the outcome comes as events with that id: `open`
   * (the handshake worked, with the subprotocol the server chose), or `error` then `close` (code 1006) if it did not. Events can reach JS
   * before this promise resolves, so listeners must hold events for ids they do not know yet (adapters.ts does).
   */
  open(url: string, subprotocols: string[], spkiPinsBase64: string[], headers: Record<string, string>): Promise<SocketId>
  /** One text frame. Rejects 'not_open' when the socket is not open. */
  send(socketId: SocketId, text: string): Promise<void>
  /** Starts the close handshake. A `close` event follows. Resolves also for an unknown or closed id. */
  close(socketId: SocketId, code: number, reason: string): Promise<void>
}

export interface PVSocketEvents {
  /** `protocol` is the subprotocol the server agreed to, '' when it chose none. */
  open: { socketId: SocketId; protocol: string }
  message: { socketId: SocketId; text: string }
  /** Once per socket, last. `code` is 1006 when the link dropped or never opened. */
  close: { socketId: SocketId; code: number; reason: string }
  /** A failure that is followed by `close`: a TLS or pin failure, a refused connection. `message` is for logs, never shown. */
  error: { socketId: SocketId; message: string }
}

// ---------------------------------------------------------------------------------------------------------------------------------
// PVTelecom: Android's Telecom framework, self-managed (A3-ANDROID.md, "Calls"). `callId` is the calling engine's call id.

export type AudioRoute = 'earpiece' | 'speaker' | 'bluetooth'

export interface TelecomCall {
  callId: string
  /** What the incoming-call screen shows. */
  number: string
  name: string
}

/** Why the app ends a call (maps to Telecom's DisconnectCause). */
export type EndReason = 'local' | 'remote' | 'rejected' | 'missed' | 'answered_elsewhere' | 'error'

export interface AudioRoutes {
  current: AudioRoute
  available: AudioRoute[]
}

export type PermissionState = 'granted' | 'denied'

export interface TelecomPermissions {
  microphone: PermissionState
  notifications: PermissionState
  /** The full-screen-intent special access (Android 14+; always 'granted' before). */
  fullScreenIntent: PermissionState
  phoneState: PermissionState
}

/** Whether an incoming call can be heard and seen on this phone now. */
export interface RingState {
  /** The app's notifications: a call's ringtone is a notification sound, so without them a call is silent. */
  notifications: PermissionState
  /** The "Incoming calls" channel: `off` or `silent` when the person turned it down in the phone's settings. */
  channel: 'ok' | 'silent' | 'off'
  fullScreenIntent: PermissionState
  /** `restricted`: the person (or a battery manager) forbids this app to run in the background. */
  background: 'ok' | 'restricted'
  /** "Stay connected" is in force: its foreground service was not refused. */
  stayConnected: boolean
  /** `on`: Android stops this app when it was not used for some months (Android 11 and later, until the person switches it off for the app). */
  pauseIfUnused: 'on' | 'off'
}

/** What `openRingSettings` has a settings page for. */
export type RingSetting = 'notifications' | 'channel' | 'full_screen' | 'background' | 'unused'

export interface PVTelecom {
  /** Registers the self-managed PhoneAccount. Idempotent; call at start. */
  registerPhoneAccount(): Promise<void>
  /** Hands an incoming call to Telecom, which shows the incoming-call notification (full-screen intent on the lock screen). */
  reportIncomingCall(call: TelecomCall): Promise<void>
  /**
   * Registers an outgoing call with Telecom (so audio focus, Bluetooth and the 911 handoff rules apply). An emergency call that
   * PhotonVox carries itself (the engine's voip911: a phone with no cellular service) arrives with `number: 'emergency'` (EMERGENCY_LABEL
   * in the hub), never the dialed digits: Kotlin gives Telecom `sip:emergency@photonvox.invalid` for the self-managed account and never
   * a `tel:` emergency number, so no cellular call can result. A real emergency number ('911', or what the OS says) rejects
   * 'emergency_number' and is never placed: on a phone with service the app hands it to the dialer (PVDevice.openDialer) instead.
   * A call to an ordinary extension whose digits the OS also calls an emergency number (112 as a colleague's line, A1-PLAN §11.6; the hub's
   * route() decided) arrives with `number: 'extension'` (EXTENSION_LABEL), never the digits: Kotlin gives Telecom
   * `sip:extension@photonvox.invalid`, which has no digit Telecom could read as an emergency number.
   */
  startOutgoingCall(call: TelecomCall): Promise<void>
  /**
   * The call is connected (answered, or the far end answered). Rejects 'no_call' for a call Telecom or the user already ended (or never
   * knew): the caller treats that as the call being over and ends its own state for it (the hub does).
   */
  setActive(callId: string): Promise<void>
  /** Rejects 'no_call' like setActive. */
  setHeld(callId: string): Promise<void>
  endCall(callId: string, reason: EndReason): Promise<void>
  setMuted(muted: boolean): Promise<void>
  setAudioRoute(route: AudioRoute): Promise<void>
  getAudioRoutes(): Promise<AudioRoutes>
  /**
   * Plays (true) or stops (false) the local ringback tone of an outgoing call that is ringing at the far end without early media (Kotlin:
   * ToneGenerator on the voice-call stream, so it follows the call's route). Idempotent; resolves also with no audio to play it on. The
   * hub turns it on while the engine's tone is 'ringback' and off on answer, early media, end and wipe; Kotlin also stops it when the
   * call is answered (setActive) and when no call is left. Never played for an emergency handoff (nothing reaches Telecom for that).
   */
  setRingback(on: boolean): Promise<void>
  /**
   * Asks for what is missing, one system prompt after another, and resolves with where each stands. The full-screen-intent special
   * access opens the system settings page (it has no dialog), so it resolves as 'denied' and is read again on the next call.
   */
  requestPermissions(): Promise<TelecomPermissions>
  /** Reads whether a call can ring here (December audit, APP-5). Asks the person nothing. */
  getRingState(): Promise<RingState>
  /** Opens the phone's settings page for it (or the app's own page). Rejects 'bad_setting' and 'no_settings'. */
  openRingSettings(what: RingSetting): Promise<void>
  /**
   * Takes away the missed-call notifications (Kotlin posts one when an incoming call ends here as `missed`, or stops ringing by a cancel push):
   * the person looked at Recents, or signs out.
   */
  clearMissedCalls(): Promise<void>
}

export interface PVTelecomEvents {
  /** The user answered from the system UI (a notification action, the lock screen, a Bluetooth button). */
  answer: { callId: string }
  /** The user declined. */
  reject: { callId: string }
  /** Telecom ended the call (the user hung up in the system UI, an emergency call took over, a cellular call arrived). */
  disconnect: { callId: string }
  hold: { callId: string }
  unhold: { callId: string }
  mute: { muted: boolean }
  audioRoute: AudioRoutes
}

// ---------------------------------------------------------------------------------------------------------------------------------
// PVForeground: the foreground service (types microphone and phoneCall) that keeps the process, and so the signaling socket, alive.

export interface PVForeground {
  /** Starts it with an ongoing notification. Idempotent: a second call updates the notification. */
  start(options: { title: string; text: string }): Promise<void>
  /** Resolves also when it was not running. */
  stop(): Promise<void>
}

// ---------------------------------------------------------------------------------------------------------------------------------
// PVDevice: what the phone is, and the cellular state `route()` needs to decide whether 911 goes to the phone's dialer.

export type ServiceState = 'in_service' | 'emergency_only' | 'out_of_service' | 'power_off'
export type SimState = 'absent' | 'locked' | 'ready' | 'network_locked' | 'unknown'

export interface CellularState {
  /** There is a phone in the device. False on a Wi-Fi tablet, and on one whose SIM card is for data only: it has a radio, and no phone to call 911 with. */
  hasTelephony: boolean
  serviceState: ServiceState
  airplaneMode: boolean
  simState: SimState
}

/** Build-time values (Gradle properties through BuildConfig). Delivered as the module's constants, so they are read without a call. */
export interface BuildConfigValues {
  apiOrigin: string
  gatewayUrl: string
  /** Base64 SHA-256 SPKI pins (PVSocketOpenOptions.spkiPinsBase64); empty = normal TLS; 'none' (config.ts NO_PINS) also drops a pairing's pin. */
  gatewaySpkiPins: string[]
  firebaseConfigured: boolean
  debug: boolean
  versionName: string
  versionCode: number
  /** The git commit the build was made from (10 hex digits, "-dirty" when there were changes that were not committed); '' when unknown. */
  commit: string
  /** PhotonID sign-in (docs/A3-SIGNIN.md): the issuer, this app's public client id and the PhotonVox project id. All three empty: no Sign in button. */
  oidcIssuer: string
  oidcClientId: string
  oidcProject: string
  /** The Photon host of the verified link PhotonID hands the browser back through (docs/A3-SIGNIN.md section 6); '' = the app's own scheme. */
  oidcRedirectHost: string
}

export interface PVDevice {
  getCellularState(): Promise<CellularState>
  /** TelephonyManager.isEmergencyNumber (API 29+; false below it, and false when the system will not say). */
  isEmergencyNumber(number: string): Promise<boolean>
  /** Opens the system dialer with `number` filled in (ACTION_DIAL; never ACTION_CALL, which cannot place an emergency call). */
  openDialer(number: string): Promise<void>
  getModel(): Promise<string>
  getOsVersion(): Promise<string>
  /** The version with the commit it was built from, '0.1.0+1a2b3c4d5e': what the phone reports to the servers as `app_version`. */
  getAppVersion(): Promise<string>
  /**
   * The lock screen shows the app only while a call exists, and then only the call screen may be reachable there. Leaving it (to the
   * dialer, to add a call) asks first: resolves true when the keyguard is not showing or the person unlocks it
   * (KeyguardManager.requestDismissKeyguard), false when they cancel or the system refuses. Never rejects.
   */
  requestUnlock(): Promise<boolean>
  /**
   * `count` random bytes (16 to 64; else rejects 'invalid_count') from java.security.SecureRandom, base64url. Hermes has no secure random of its
   * own, and the sign-in's PKCE verifier and state must not come from Math.random.
   */
  randomBytes(count: number): Promise<Base64Url>
  /**
   * Opens `url` in the phone's browser (ACTION_VIEW, BROWSABLE) for the PhotonID sign-in. Only an https URL (http in a debug build) on the host of
   * the build's PhotonID issuer is opened; anything else rejects 'invalid_url'. Rejects 'no_browser' and 'browser_blocked' like openDialer.
   */
  openBrowser(url: string): Promise<void>
}

/** PVDevice's constants (NativeModules.PVDevice.buildConfig). The one thing in the contract that is not a Promise. */
export interface PVDeviceConstants {
  buildConfig: BuildConfigValues
}

// ---------------------------------------------------------------------------------------------------------------------------------
// PVPush: FCM. Inert without google-services.json: getToken resolves null and nothing is ever emitted; no method throws for that reason.

export interface PVPush {
  /** The FCM registration token, or null when Firebase is not configured in this build (or has no token yet). */
  getToken(): Promise<string | null>
  /**
   * Signing out: the push address stops working and the next getToken makes a new one. Resolves also without Firebase or a network (the native
   * side ignores every push while no pairing is stored, so nothing rings either way).
   */
  deleteToken(): Promise<void>
  /**
   * Shows, or takes away, the notification that this phone was signed out: it neither rings nor calls, 911 included. Kotlin shows it itself when the
   * gateway's push says so (`t` "signed_out": the app was not connected).
   */
  setSignedOutNotice(on: boolean): Promise<void>
}

export interface PVPushEvents {
  /** A new or refreshed FCM token: register it with the gateway. */
  token: { token: string }
  /** A data message (the gateway's wake-up for a call, or `t` "signed_out"). Values are strings, as FCM delivers them. */
  message: { data: Record<string, string> }
}

// ---------------------------------------------------------------------------------------------------------------------------------

/** Every module, as the app holds them. */
export interface Native {
  keystore: PVKeystore
  secureStore: PVSecureStore
  socket: PVSocket
  telecom: PVTelecom
  foreground: PVForeground
  device: PVDevice
  push: PVPush
}

/** The events of each module, by event name. A module without events is not listed. */
export interface NativeEvents {
  PVSocket: PVSocketEvents
  PVTelecom: PVTelecomEvents
  PVPush: PVPushEvents
}

/**
 * The contract as data: each module's native name, its methods (the Kotlin @ReactMethod names, in the order of the interfaces above) and
 * its events. The drift test checks the Kotlin against this and this against the interfaces' fakes.
 */
export const CONTRACT = {
  PVKeystore: { methods: ['ensureKey', 'sign', 'hasKey', 'deleteKey'], events: [] },
  PVSecureStore: { methods: ['get', 'set', 'remove', 'clear'], events: [] },
  PVSocket: { methods: ['open', 'send', 'close'], events: ['open', 'message', 'close', 'error'] },
  PVTelecom: {
    methods: [
      'registerPhoneAccount', 'reportIncomingCall', 'startOutgoingCall', 'setActive', 'setHeld', 'endCall', 'setMuted', 'setAudioRoute',
      'getAudioRoutes', 'setRingback', 'requestPermissions', 'getRingState', 'openRingSettings', 'clearMissedCalls',
    ],
    events: ['answer', 'reject', 'disconnect', 'hold', 'unhold', 'mute', 'audioRoute'],
  },
  PVForeground: { methods: ['start', 'stop'], events: [] },
  PVDevice: {
    methods: [
      'getCellularState', 'isEmergencyNumber', 'openDialer', 'getModel', 'getOsVersion', 'getAppVersion', 'requestUnlock', 'randomBytes', 'openBrowser',
    ],
    events: [],
  },
  PVPush: { methods: ['getToken', 'deleteToken', 'setSignedOutNotice'], events: ['token', 'message'] },
} as const satisfies Record<string, { methods: readonly string[]; events: readonly string[] }>

export type ModuleName = keyof typeof CONTRACT
